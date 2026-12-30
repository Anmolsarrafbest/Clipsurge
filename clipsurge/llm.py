# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Model connections: any OpenAI-compatible endpoint with ordered 3-model Gemini free-tier
fallback chain (Helium -> Hydrogen -> 3.5 Flash Lite) and local RPM/RPD guardrails."""
from datetime import datetime, timezone
import json
import os
from zoneinfo import ZoneInfo
from pathlib import Path
import re
import sys
import threading
import time

import httpx
from . import env_config, settings

QUOTA_FILE = Path(__file__).resolve().parent.parent / "data" / "cache" / "llm_quota.json"
TRANSIENT_STATUSES = {500, 502, 503, 504}
AUTH_STATUSES = {401, 403}
UNSUPPORTED_STATUSES = {404}
RETRY_BACKOFF_SEC = 2.5

# Lightweight per-model RPM pacing only (Google's real HTTP 429 drives failover).
# Counts are telemetry. Only explicit daily 429s set a persistent daily block.
DEFAULT_MODEL_SPACING_SEC = {
    "helium": 13.0,
    "hydrogen": 13.0,
    "3.5-flash-lite": 4.0,
}


class RateLimitError(RuntimeError):
    """Raised when the LLM endpoint responds with HTTP 429 or the runaway per-run fuse is hit."""


class AuthError(RuntimeError):
    """Raised on HTTP 401/403 so callers fail closed immediately without trying fallback models."""


_req_lock = threading.Lock()
_req_count = 0
_daily_exhausted_models: dict[str, float] = {}
_rpm_429_strikes: dict[str, int] = {}
_outage_strikes: dict[str, int] = {}
_tripped_models: set[str] = set()
_last_call_ts: dict[str, float] = {}
_last_meta: dict = {}
CIRCUIT_BREAKER_STRIKES = 2


def reset_request_budget():
    global _req_count
    with _req_lock:
        _req_count = 0
        _daily_exhausted_models.clear()
        _rpm_429_strikes.clear()
        _outage_strikes.clear()
        _tripped_models.clear()
        _last_call_ts.clear()


def requests_used():
    with _req_lock:
        return _req_count


def last_call_meta() -> dict:
    return dict(_last_meta)


def _consume_request_budget():
    global _req_count
    cap = env_config.llm_max_requests_per_run()
    with _req_lock:
        if _req_count >= cap:
            raise RateLimitError(f"LLM_MAX_REQUESTS_PER_RUN limit reached ({cap})")
        _req_count += 1


def _pacific_day() -> str:
    return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


def _spacing_for_model(mid: str) -> float:
    low = (mid or "").lower()
    for needle, gap in DEFAULT_MODEL_SPACING_SEC.items():
        if needle in low:
            return gap
    return 4.0


def next_pacific_midnight_utc(now_utc: datetime | None = None) -> str:
    """Return ISO-8601 UTC string for the next midnight in America/Los_Angeles (Google RPD reset)."""
    from datetime import timedelta
    try:
        from zoneinfo import ZoneInfo
        pt = ZoneInfo("America/Los_Angeles")
    except Exception:
        pt = timezone(timedelta(hours=-8))
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local = now.astimezone(pt)
    next_day = local.date() + timedelta(days=1)
    midnight_pt = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=pt)
    return midnight_pt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def classify_429(response_or_body) -> tuple[bool, float | None]:
    """Classify HTTP 429 body/response as (is_daily_rpd, retry_delay_sec)."""
    if isinstance(response_or_body, dict):
        raw_text = json.dumps(response_or_body)
    elif isinstance(response_or_body, str):
        raw_text = response_or_body
    else:
        try:
            raw_text = json.dumps(response_or_body.json())
        except Exception:
            raw_text = str(getattr(response_or_body, "text", "") or "")
    low = raw_text.lower()
    is_daily = bool(
        re.search(r"perday|requestsperday|per\s+day|daily\s+(?:quota|limit)|rpd", low)
    )
    retry_delay = None
    m = re.search(r'retrydelay["\']?\s*[:=]\s*["\']?(\d+(?:\.\d+)?)s?', low)
    if m:
        try:
            retry_delay = float(m.group(1))
        except ValueError:
            retry_delay = None
    return is_daily, retry_delay


_classify_429 = classify_429


def _load_quota(quota_path: Path | None = None) -> dict:
    path = Path(quota_path) if quota_path is not None else QUOTA_FILE
    today = _pacific_day()
    if not path.is_file():
        return {"day": today, "counts": {}, "blocked_until": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            counts = data.get("counts") if (data.get("day") == today and isinstance(data.get("counts"), dict)) else {}
            blocked = data.get("blocked_until") if isinstance(data.get("blocked_until"), dict) else {}
            return {"day": today, "counts": counts, "blocked_until": blocked}
    except (OSError, ValueError):
        pass
    return {"day": today, "counts": {}, "blocked_until": {}}


def _block_model_until_pacific_midnight(mid: str, quota_path: Path | None = None, *, now_utc: datetime | None = None) -> str:
    until = next_pacific_midnight_utc(now_utc)
    data = _load_quota(quota_path)
    data.setdefault("blocked_until", {})[mid] = until
    _save_quota(data, quota_path)
    return until


def _is_model_blocked_rpd(mid: str, quota_path: Path | None = None, *, now_utc: datetime | None = None) -> bool:
    raw = _load_quota(quota_path).get("blocked_until", {}).get(mid)
    if not raw:
        return False
    try:
        until = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc)
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        return now < until
    except ValueError:
        return False


def _save_quota(data: dict, quota_path: Path | None = None) -> None:
    path = Path(quota_path) if quota_path is not None else QUOTA_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _increment_daily_count(mid: str, quota_path: Path | None = None) -> int:
    data = _load_quota(quota_path)
    counts = data.setdefault("counts", {})
    counts[mid] = int(counts.get(mid, 0)) + 1
    _save_quota(data, quota_path)
    return counts[mid]


def _wait_model_spacing(mid: str, min_gap: float) -> None:
    with _req_lock:
        prev = _last_call_ts.get(mid)
    if prev is not None:
        wait = min_gap - (time.monotonic() - prev)
        if wait > 0:
            time.sleep(wait)
    with _req_lock:
        _last_call_ts[mid] = time.monotonic()


PRESETS = {
    "lmstudio": {"name": "LM Studio (local)", "base_url": "http://127.0.0.1:1234/v1"},
    "ollama": {"name": "Ollama (local)", "base_url": "http://127.0.0.1:11434/v1"},
    "llamacpp": {"name": "llama.cpp server (local)", "base_url": "http://127.0.0.1:8080/v1"},
    "openai": {"name": "OpenAI", "base_url": "https://api.openai.com/v1"},
    "openrouter": {"name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1"},
    "anthropic": {"name": "Claude (Anthropic API)", "base_url": "https://api.anthropic.com/v1"},
    "agent": {"name": "Agent (OpenAI-compatible)", "base_url": "http://127.0.0.1:8642/v1"},
    "custom": {"name": "Custom endpoint", "base_url": ""},
}


def _headers(p):
    return {"Authorization": "Bearer " + p["api_key"]} if p.get("api_key") else {}


def list_models(p):
    r = httpx.get(p["base_url"].rstrip("/") + "/models", headers=_headers(p), timeout=6)
    r.raise_for_status()
    return [m["id"] for m in r.json().get("data", []) if "embed" not in m["id"].lower()]


def test(p):
    """Returns {ok, models, model, ms, reply, error}."""
    out = {"ok": False, "models": [], "error": None}
    try:
        out["models"] = list_models(p)
    except Exception as e:
        if not p.get("model"):
            out["error"] = f"Cannot list models at {p['base_url']} ({type(e).__name__}). Type a model name and test again."
            return out
    mid = p.get("model") or (out["models"][0] if out["models"] else None)
    out["model"] = mid
    if not mid:
        out["error"] = "Connected, but no model is loaded"
        return out
    try:
        t = time.time()
        r = httpx.post(
            p["base_url"].rstrip("/") + "/chat/completions",
            headers=_headers(p),
            timeout=120,
            json={"model": mid, "max_tokens": 16, "messages": [{"role": "user", "content": "Reply with: ok"}]},
        )
        r.raise_for_status()
        out["ms"] = int((time.time() - t) * 1000)
        out["reply"] = re.sub(r"<think>.*?</think>", "", r.json()["choices"][0]["message"]["content"], flags=re.S).strip()[:40]
        out["ok"] = True
    except Exception as e:
        out["error"] = f"Model call failed ({type(e).__name__}: {str(e)[:80]})"
    return out


def _env_provider(role="rating"):
    base_url = env_config.llm_base_url()
    model = env_config.llm_model(role)
    if not base_url:
        return None
    if not base_url and not model:
        return None
    return {
        "id": "env",
        "name": "ENV OpenAI-compatible",
        "kind": "openai" if "openai.com" in base_url.lower() else ("gemini" if "googleapis.com" in base_url.lower() else "custom"),
        "base_url": base_url,
        "api_key": env_config.llm_api_key(),
        "model": model,
        "enabled": True,
        "from_env": True,
    }


def provider(role="rating"):
    if os.environ.get("CLIPSURGE_OFFLINE") == "1":
        return None
    env_p = _env_provider(role)
    if env_p is not None:
        return env_p
    ai = settings.get()["ai"]
    provs = [p for p in ai["providers"] if p.get("enabled") and p.get("base_url")]
    want = ai["roles"].get(role) or ""
    for p in provs:
        if p["id"] == want:
            return p
    return provs[0] if provs else None


def _is_remote_missing_key(p):
    if not p or not p.get("from_env"):
        return False
    url = (p.get("base_url") or "").lower()
    is_local = "localhost" in url or "127.0.0.1" in url
    return (not is_local) and not (p.get("api_key") or "").strip()


def model_id(role="rating"):
    """Name of the primary model that would answer, or None when nothing is reachable."""
    p = provider(role)
    if not p or _is_remote_missing_key(p):
        return None
    if p.get("model"):
        return p["model"]
    try:
        m = list_models(p)
        return m[0] if m else None
    except Exception:
        return None


def model_chain(role="rating") -> list[str]:
    """Return ordered fallback model chain for the active provider."""
    p = provider(role)
    if not p or _is_remote_missing_key(p):
        return []
    if p.get("from_env"):
        chain = env_config.llm_model_fallback_chain(role)
        if chain:
            return chain
    primary = model_id(role)
    return [primary] if primary else []


def all_models_exhausted(role="vision", quota_path: Path | None = None) -> bool:
    """Honor persisted reset times and expire in-process blocks without a restart."""
    chain = model_chain(role)
    with _req_lock:
        exhausted = {m for m, until in _daily_exhausted_models.items() if until > time.time()}
        tripped = set(_tripped_models)
    return bool(chain) and all(m in exhausted or m in tripped or _is_model_blocked_rpd(m, quota_path)
                               for m in chain)


def _parse_json_reply(txt):
    txt = re.sub(r"<think>.*?</think>", "", txt or "", flags=re.S).strip()
    m = re.search(r"(\[.*\]|\{.*\})", txt, flags=re.S)
    return json.loads(m.group(1)) if m else None


def _post_once(p, mid, messages, max_tokens, temperature, t_sec):
    url = p["base_url"].rstrip("/") + "/chat/completions"
    body = {"model": mid, "temperature": temperature, "max_tokens": max_tokens, "messages": messages}
    if mid.startswith(("gemini-3.5-flash", "gemini-4-", "gemini-helium")):
        body.pop("temperature", None)
    if p.get("kind") == "gemini":
        return httpx.post(url, headers=_headers(p), timeout=t_sec, json=body)
    r = httpx.post(url, headers=_headers(p), timeout=t_sec, json={**body, "reasoning_effort": "none"})
    if r.status_code == 400:
        _consume_request_budget()
        r = httpx.post(url, headers=_headers(p), timeout=t_sec, json=body)
    return r


def _chat_with_fallback(
    p,
    chain,
    messages,
    max_tokens,
    temperature=0.3,
    timeout=None,
    *,
    quota_path: Path | None = None,
    deadline: float | None = None,
) -> dict | None:
    """Execute ordered fallback chain with circuit breaker, retry, RPM spacing, deadline defer, and HTTP-200-only RPD caps."""
    global _last_meta
    t_sec = timeout if timeout is not None else env_config.llm_timeout_sec(30)
    attempts = []
    saw_rate_limit = False
    saw_outage = False

    def _sleep_or_defer(wait_s: float, mid_label: str) -> bool:
        """Sleep wait_s unless deadline would be exceeded; return True when caller must defer (return None)."""
        global _last_meta
        w = max(0.0, float(wait_s))
        if deadline is not None and (time.time() + w) > float(deadline):
            attempts.append({"model": mid_label, "status": "deadline_deferred", "wait_sec": round(w, 2)})
            _last_meta = {
                "data": None, "model_used": None, "attempts": attempts,
                "status": "deferred", "error_kind": "deadline",
                "reason": f"Retry wait ({w:.1f}s) would exceed deadline",
            }
            return True
        if w > 0.0:
            time.sleep(w)
        return False

    for mid in chain:
        min_gap = _spacing_for_model(mid)
        with _req_lock:
            is_tripped = mid in _tripped_models
            is_daily_exhausted = _daily_exhausted_models.get(mid, 0) > time.time()
        if not is_daily_exhausted and _is_model_blocked_rpd(mid, quota_path):
            is_daily_exhausted = True
        if is_tripped:
            attempts.append({"model": mid, "status": "circuit_breaker_open"})
            saw_outage = True
            continue
        if is_daily_exhausted:
            attempts.append({"model": mid, "status": "daily_429_exhausted"})
            saw_rate_limit = True
            continue

        model_outage = False
        outage_tries = 0
        rpm_tries = 0
        # RPM 429 retries the SAME model up to 3 attempts (sleeping retryDelay+1s capped at 65s).
        # 5xx outage retries at most once (2 total tries) before failing over.
        while True:
            try_num = outage_tries + rpm_tries
            try:
                if deadline is not None:
                    with _req_lock:
                        prev = _last_call_ts.get(mid)
                    wait = 0 if prev is None else max(0., min_gap - (time.monotonic()-prev))
                    if _sleep_or_defer(wait, mid):
                        return None
                    with _req_lock:
                        _last_call_ts[mid] = time.monotonic()
                    if time.time() >= deadline:
                        _sleep_or_defer(.01, mid)
                        return None
                _consume_request_budget()
            except RateLimitError as exc:
                attempts.append({"model": mid, "status": "run_budget_exhausted", "error": str(exc)})
                saw_rate_limit = True
                _last_meta = {
                    "data": None, "model_used": None, "attempts": attempts,
                    "status": "rate_limited", "error_kind": "rate_limited", "reason": str(exc),
                }
                return _last_meta

            if deadline is None:
                _wait_model_spacing(mid, min_gap)
            try:
                timeout_sec = t_sec if deadline is None else min(t_sec, max(.01, deadline - time.time()))
                r = _post_once(p, mid, messages, max_tokens, temperature, timeout_sec)
            except RateLimitError:
                return None
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                model_outage = True
                saw_outage = True
                outage_tries += 1
                attempts.append({"model": mid, "try": try_num + 1, "status": type(exc).__name__})
                if outage_tries < 2:
                    if _sleep_or_defer(RETRY_BACKOFF_SEC, mid):
                        return None
                    continue
                break

            code = int(r.status_code)
            if code in AUTH_STATUSES:
                attempts.append({"model": mid, "try": try_num + 1, "status": f"http_{code}"})
                _last_meta = {
                    "data": None, "model_used": None, "attempts": attempts,
                    "status": "auth_error", "error_kind": "auth_error", "reason": f"HTTP {code}",
                }
                raise AuthError(f"HTTP {code} authentication/authorization error")
            if code == 429:
                is_daily, retry_delay = classify_429(r)
                saw_rate_limit = True
                if is_daily:
                    until = _block_model_until_pacific_midnight(mid, quota_path)
                    with _req_lock:
                        _daily_exhausted_models[mid] = datetime.fromisoformat(until.replace("Z", "+00:00")).timestamp()
                    attempts.append({"model": mid, "try": try_num + 1, "status": "http_429_daily"})
                    break
                rpm_tries += 1
                if rpm_tries < 3:
                    wait_s = min(65.0, float(retry_delay or 10.0) + 1.0)
                    if _sleep_or_defer(wait_s, mid):
                        return None
                    attempts.append({"model": mid, "try": try_num + 1, "status": "http_429_rpm_retry"})
                    continue
                # Minute and token throttles must never consume the rest of the day.
                cooldown = float(retry_delay or 60.0) + 1
                with _req_lock:
                    _last_call_ts[mid] = time.monotonic() + cooldown - min_gap
                attempts.append({"model": mid, "try": try_num + 1, "status": "http_429_rpm_deferred"})
                break
            if code in UNSUPPORTED_STATUSES or code == 400:
                print(f"[llm] Skipping unsupported model '{mid}' (HTTP {code})", file=sys.stderr, flush=True)
                attempts.append({"model": mid, "try": try_num + 1, "status": f"http_{code}"})
                break
            if code in TRANSIENT_STATUSES:
                model_outage = True
                saw_outage = True
                outage_tries += 1
                attempts.append({"model": mid, "try": try_num + 1, "status": f"http_{code}"})
                if outage_tries < 2:
                    if _sleep_or_defer(RETRY_BACKOFF_SEC, mid):
                        return None
                    continue
                break
            if code >= 400:
                attempts.append({"model": mid, "try": try_num + 1, "status": f"http_{code}"})
                break

            # Count RPD only on completed HTTP 200 responses (never on 502/503/504 or timeouts).
            _increment_daily_count(mid, quota_path)
            try:
                content = r.json()["choices"][0]["message"]["content"] or ""
                parsed = _parse_json_reply(content)
            except Exception:
                parsed = None
            if parsed is None:
                outage_tries += 1
                attempts.append({"model": mid, "try": try_num + 1, "status": "empty_or_non_json"})
                if outage_tries < 2:
                    if _sleep_or_defer(RETRY_BACKOFF_SEC, mid):
                        return None
                    continue
                break

            with _req_lock:
                _outage_strikes[mid] = 0
                _rpm_429_strikes[mid] = 0
            attempts.append({"model": mid, "try": try_num + 1, "status": "ok"})
            _last_meta = {
                "data": parsed, "model_used": mid, "attempts": attempts,
                "status": "ok", "error_kind": None, "reason": None,
            }
            return _last_meta

        if model_outage:
            with _req_lock:
                strikes = _outage_strikes.get(mid, 0) + 1
                _outage_strikes[mid] = strikes
                if strikes >= CIRCUIT_BREAKER_STRIKES:
                    _tripped_models.add(mid)

    if saw_rate_limit:
        final_status = "rate_limited"
        error_kind = "rate_limited"
    elif saw_outage:
        final_status = "unavailable"
        error_kind = "outage_5xx"
    else:
        final_status = "unavailable"
        error_kind = "other"
    reason = f"All models in chain failed ({len(attempts)} attempt(s))"
    _last_meta = {
        "data": None, "model_used": None, "attempts": attempts,
        "status": final_status, "error_kind": error_kind, "reason": reason,
    }
    return _last_meta


def _chat(p, mid, messages, max_tokens, temperature=0.3, timeout=None):
    """Direct single-model call kept for backward compatibility with existing callers/tests."""
    _consume_request_budget()
    t_sec = timeout if timeout is not None else env_config.llm_timeout_sec(30)
    r = _post_once(p, mid, messages, max_tokens, temperature, t_sec)
    if r.status_code == 429:
        raise RateLimitError("HTTP 429 rate limited")
    if r.status_code in AUTH_STATUSES:
        raise AuthError(f"HTTP {r.status_code}")
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"] or ""


def stream_chat(messages, role="rating", max_tokens=1400, temperature=0.6):
    """Yields the answer piece by piece. Hidden reasoning (<think>...</think>) is never shown."""
    p = provider(role)
    mid = model_id(role)
    if not p or not mid:
        yield "No AI model is connected. Add one under Settings > AI and agents (LM Studio, Ollama, or a model Clipsurge runs for you), then ask again."
        return
    url = p["base_url"].rstrip("/") + "/chat/completions"
    body = {"model": mid, "temperature": temperature, "max_tokens": max_tokens, "messages": messages, "stream": True}
    try:
        for extra in ({"reasoning_effort": "none"}, {}):
            with httpx.stream("POST", url, headers=_headers(p), json={**body, **extra}, timeout=httpx.Timeout(180, connect=8)) as r:
                if r.status_code == 400 and extra:
                    continue
                if r.status_code >= 400:
                    r.read()
                    yield f"The model returned an error ({r.status_code}): {r.text[:160]}"
                    return
                buf, hidden, got = "", False, False
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    d = line[5:].strip()
                    if d == "[DONE]":
                        break
                    try:
                        piece = json.loads(d)["choices"][0].get("delta", {}).get("content") or ""
                    except Exception:
                        continue
                    buf += piece
                    while True:
                        if hidden:
                            k = buf.find("</think>")
                            if k < 0:
                                buf = buf[-8:]
                                break
                            buf = buf[k + 8:]
                            hidden = False
                        else:
                            k = buf.find("<think>")
                            if k >= 0:
                                if buf[:k]:
                                    got = True
                                    yield buf[:k]
                                buf = buf[k + 7:]
                                hidden = True
                            else:
                                keep = 7 if buf.endswith(("<", "<t", "<th", "<thi", "<thin", "<think")) else 0
                                out, buf = (buf[:-keep], buf[-keep:]) if keep else (buf, "")
                                if out:
                                    got = True
                                    yield out
                                break
                if buf and not hidden:
                    got = True
                    yield buf
                if not got:
                    yield "(The model sent an empty answer. Try again, or use a model that is not a reasoning model.)"
                return
    except httpx.ConnectError:
        yield f"Cannot reach the model at {p['base_url']}. Is it running?"
    except Exception as e:
        yield f"The model call failed ({type(e).__name__}: {str(e)[:120]})"


def chat_json_with_meta(
    system,
    user,
    max_tokens=2000,
    role="rating",
    *,
    quota_path: Path | None = None,
    chain_override: list[str] | None = None,
    deadline: float | None = None,
) -> dict | None:
    p = provider(role)
    chain = list(chain_override) if chain_override is not None else model_chain(role)
    if not p or not chain or _is_remote_missing_key(p):
        return {"data": None, "model_used": None, "attempts": [], "status": "unavailable", "reason": "No AI model connected"}
    return _chat_with_fallback(
        p, chain, [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens, quota_path=quota_path, deadline=deadline,
    )


def chat_multimodal_json_with_meta(
    system,
    user_content,
    max_tokens=2000,
    role="vision",
    *,
    quota_path: Path | None = None,
    chain_override: list[str] | None = None,
    deadline: float | None = None,
) -> dict | None:
    p = provider(role)
    chain = list(chain_override) if chain_override is not None else model_chain(role)
    if not p or not chain or _is_remote_missing_key(p):
        return {"data": None, "model_used": None, "attempts": [], "status": "unavailable", "reason": "No AI model connected"}
    return _chat_with_fallback(
        p, chain, [{"role": "system", "content": system}, {"role": "user", "content": user_content}],
        max_tokens, quota_path=quota_path, deadline=deadline,
    )


def chat_json(system, user, max_tokens=2000, role="rating", *, chain_override=None, deadline=None):
    try:
        res = chat_json_with_meta(system, user, max_tokens=max_tokens, role=role, chain_override=chain_override, deadline=deadline)
    except AuthError:
        return None
    if res is None:
        return None
    if res["status"] == "rate_limited":
        raise RateLimitError(res["reason"])
    return res["data"]


def chat_multimodal_json(system, user_content, max_tokens=2000, role="vision", *, chain_override=None, deadline=None):
    """OpenAI-compatible multimodal chat returning parsed JSON. Raises RateLimitError on 429/cap."""
    res = chat_multimodal_json_with_meta(system, user_content, max_tokens=max_tokens, role=role, chain_override=chain_override, deadline=deadline)
    if res is None:
        return None
    if res["status"] == "rate_limited":
        raise RateLimitError(res["reason"])
    return res["data"]
