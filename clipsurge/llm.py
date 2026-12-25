# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Model connections: any OpenAI-compatible endpoint (LM Studio, Ollama, llama.cpp, vLLM,
OpenRouter, OpenAI, or an agent that exposes /v1/chat/completions). Always optional."""
import json, re, threading, time
import httpx
from . import env_config, settings


class RateLimitError(RuntimeError):
    """Raised when the LLM endpoint responds with HTTP 429 or the per-run cap is hit."""


_req_lock = threading.Lock()
_req_count = 0


def reset_request_budget():
    global _req_count
    with _req_lock:
        _req_count = 0


def requests_used():
    with _req_lock:
        return _req_count


def _consume_request_budget():
    global _req_count
    cap = env_config.llm_max_requests_per_run()
    with _req_lock:
        if _req_count >= cap:
            raise RateLimitError(f"LLM_MAX_REQUESTS_PER_RUN limit reached ({cap})")
        _req_count += 1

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
        if not p.get("model"):   # some providers hide /models: a typed model name is enough
            out["error"] = f"Cannot list models at {p['base_url']} ({type(e).__name__}). Type a model name and test again."
            return out
    mid = p.get("model") or (out["models"][0] if out["models"] else None)
    out["model"] = mid
    if not mid:
        out["error"] = "Connected, but no model is loaded"
        return out
    try:
        t = time.time()
        r = httpx.post(p["base_url"].rstrip("/") + "/chat/completions", headers=_headers(p), timeout=120,
                       json={"model": mid, "max_tokens": 16, "messages": [{"role": "user", "content": "Reply with: ok"}]})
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
    if not base_url and not model:
        return None
    if not base_url:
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
    """Name of the model that would answer, or None when nothing is reachable."""
    p = provider(role)
    if not p or _is_remote_missing_key(p):
        return None
    if p.get("model"):
        return p["model"]   # typed by the user: trust it, calls fail softly if wrong
    try:
        m = list_models(p)
        return m[0] if m else None
    except Exception:
        return None

def _chat(p, mid, messages, max_tokens, temperature=0.3, timeout=None):
    """Chat call. Asks reasoning models (Qwen, etc.) not to think out loud: otherwise they spend the
    whole token budget on hidden reasoning and return an empty answer. Retries without the hint
    for servers that reject it. Never retries HTTP 429; raises RateLimitError instead."""
    _consume_request_budget()
    url = p["base_url"].rstrip("/") + "/chat/completions"
    t_sec = timeout if timeout is not None else env_config.llm_timeout_sec(30)
    body = {"model": mid, "temperature": temperature, "max_tokens": max_tokens, "messages": messages}
    r = httpx.post(url, headers=_headers(p), timeout=t_sec, json={**body, "reasoning_effort": "none"})
    if r.status_code == 429:
        raise RateLimitError("HTTP 429 rate limited")
    if r.status_code == 400:
        r = httpx.post(url, headers=_headers(p), timeout=t_sec, json=body)
        if r.status_code == 429:
            raise RateLimitError("HTTP 429 rate limited")
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"] or ""

def stream_chat(messages, role="rating", max_tokens=1400, temperature=0.6):
    """Yields the answer piece by piece. Hidden reasoning (<think>...</think>) is never shown."""
    p = provider(role); mid = model_id(role)
    if not p or not mid:
        yield "No AI model is connected. Add one under Settings > AI and agents (LM Studio, Ollama, or a model Clipsurge runs for you), then ask again."
        return
    url = p["base_url"].rstrip("/") + "/chat/completions"
    body = {"model": mid, "temperature": temperature, "max_tokens": max_tokens, "messages": messages, "stream": True}
    try:
        for extra in ({"reasoning_effort": "none"}, {}):
            with httpx.stream("POST", url, headers=_headers(p), json={**body, **extra}, timeout=httpx.Timeout(180, connect=8)) as r:
                if r.status_code == 400 and extra:
                    continue                               # this server does not know reasoning_effort
                if r.status_code >= 400:
                    r.read(); yield f"The model returned an error ({r.status_code}): {r.text[:160]}"; return
                buf, hidden, got = "", False, False
                for line in r.iter_lines():
                    if not line.startswith("data:"): continue
                    d = line[5:].strip()
                    if d == "[DONE]": break
                    try: piece = json.loads(d)["choices"][0].get("delta", {}).get("content") or ""
                    except Exception: continue
                    buf += piece
                    while True:                            # drop <think> blocks, even when split across chunks
                        if hidden:
                            k = buf.find("</think>")
                            if k < 0: buf = buf[-8:]; break
                            buf = buf[k + 8:]; hidden = False
                        else:
                            k = buf.find("<think>")
                            if k >= 0:
                                if buf[:k]: got = True; yield buf[:k]
                                buf = buf[k + 7:]; hidden = True
                            else:
                                keep = 7 if buf.endswith(("<", "<t", "<th", "<thi", "<thin", "<think")) else 0
                                out, buf = (buf[:-keep], buf[-keep:]) if keep else (buf, "")
                                if out: got = True; yield out
                                break
                if buf and not hidden: got = True; yield buf
                if not got: yield "(The model sent an empty answer. Try again, or use a model that is not a reasoning model.)"
                return
    except httpx.ConnectError:
        yield f"Cannot reach the model at {p['base_url']}. Is it running?"
    except Exception as e:
        yield f"The model call failed ({type(e).__name__}: {str(e)[:120]})"

def _parse_json_reply(txt):
    txt = re.sub(r"<think>.*?</think>", "", txt or "", flags=re.S).strip()
    m = re.search(r"(\[.*\]|\{.*\})", txt, flags=re.S)
    return json.loads(m.group(1)) if m else None


def chat_json(system, user, max_tokens=2000, role="rating"):
    p = provider(role)
    mid = model_id(role)
    if not p or not mid or _is_remote_missing_key(p):
        return None
    try:
        txt = _chat(p, mid, [{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens)
        return _parse_json_reply(txt)
    except RateLimitError:
        raise
    except Exception:
        return None


def chat_multimodal_json(system, user_content, max_tokens=2000, role="vision"):
    """OpenAI-compatible multimodal chat returning parsed JSON. Raises RateLimitError on HTTP 429/cap."""
    p = provider(role)
    mid = model_id(role)
    if not p or not mid or _is_remote_missing_key(p):
        return None
    txt = _chat(p, mid, [{"role": "system", "content": system}, {"role": "user", "content": user_content}], max_tokens)
    return _parse_json_reply(txt)
