import json
from unittest.mock import MagicMock, patch

import pytest

from clipsurge import llm

CHAIN = "gemini-4-helium,gemini-4-hydrogen,gemini-3.5-flash-lite"


def _ok_resp(payload):
    r = MagicMock(status_code=200)
    r.json.return_value = {"choices": [{"message": {"content": json.dumps(payload)}}]}
    return r


def _err_resp(code, body=None):
    r = MagicMock(status_code=code)
    r.json.return_value = body if body is not None else {"error": {"code": code}}
    r.text = json.dumps(r.json.return_value)
    return r


def _setup_env(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL_FALLBACK_CHAIN", CHAIN)
    monkeypatch.setenv("LLM_MAX_REQUESTS_PER_RUN", "12")
    llm.reset_request_budget()


def test_helium_502_503_fails_over_to_hydrogen(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        if json["model"] == "gemini-4-helium":
            return _err_resp(502 if len(calls) == 1 else 503)
        return _ok_resp({"ok": True})

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        res = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "hi"}], quota_path=qfile)

    assert res["status"] == "ok"
    assert res["model_used"] == "gemini-4-hydrogen"
    assert calls == ["gemini-4-helium", "gemini-4-helium", "gemini-4-hydrogen"]


def test_helium_503_hydrogen_429_fails_over_to_flash_lite(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        if json["model"] == "gemini-4-helium":
            return _err_resp(503)
        if json["model"] == "gemini-4-hydrogen":
            return _err_resp(429, {"error": {"code": 429, "message": "Quota exceeded RequestsPerDay"}})
        return _ok_resp({"ok": True})

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        res = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "hi"}], quota_path=qfile)

    assert res["status"] == "ok"
    assert res["model_used"] == "gemini-3.5-flash-lite"
    assert calls == ["gemini-4-helium", "gemini-4-helium", "gemini-4-hydrogen", "gemini-3.5-flash-lite"]


def test_all_three_models_503_returns_unavailable_with_attempts(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"

    with patch("clipsurge.llm.httpx.post", return_value=_err_resp(503)), \
         patch("clipsurge.llm.time.sleep"):
        res = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "hi"}], quota_path=qfile)

    assert res["status"] == "unavailable"
    assert res["model_used"] is None
    assert len(res["attempts"]) == 6
    assert {a["model"] for a in res["attempts"]} == {
        "gemini-4-helium", "gemini-4-hydrogen", "gemini-3.5-flash-lite"
    }


def test_http_401_fails_closed_without_calling_fallbacks(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        return _err_resp(401)

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        with pytest.raises(llm.AuthError):
            llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "hi"}], quota_path=qfile)

    assert calls == ["gemini-4-helium"]


def test_high_quota_log_counts_do_not_block_requests(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    qfile.write_text(
        json.dumps({
            "day": llm._pacific_day(),
            "counts": {"gemini-4-helium": 99, "gemini-4-hydrogen": 99, "gemini-3.5-flash-lite": 999},
        }),
        encoding="utf-8",
    )
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        return _ok_resp({"ok": True})

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        assert llm.all_models_exhausted("vision", quota_path=qfile) is False
        res = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "hi"}], quota_path=qfile)

    assert res["status"] == "ok"
    assert res["model_used"] == "gemini-4-helium"
    assert calls == ["gemini-4-helium"]
    logged = json.loads(qfile.read_text("utf-8"))
    assert logged["counts"]["gemini-4-helium"] == 100


def test_daily_429_exhausts_helium_in_memory_and_rolls_to_hydrogen(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    calls = []
    daily_429 = _err_resp(429, {"error": {"code": 429, "message": "Quota exceeded for RequestsPerDay"}})

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        if json["model"] == "gemini-4-helium":
            return daily_429
        return _ok_resp({"ok": True})

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        r1 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c1"}], quota_path=qfile)
        calls.clear()
        r2 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c2"}], quota_path=qfile)

    assert r1["model_used"] == "gemini-4-hydrogen"
    assert r2["model_used"] == "gemini-4-hydrogen"
    # Second candidate skips exhausted Helium without firing another HTTP request.
    assert calls == ["gemini-4-hydrogen"]
    assert r2["attempts"][0]["status"] == "daily_429_exhausted"


def test_transient_rpm_429_does_not_permanently_lock_out_helium(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    helium_hits = 0
    calls = []
    rpm_429 = _err_resp(429, {"error": {"code": 429, "message": "Rate limit exceeded per minute", "retryDelay": "2s"}})

    def fake_post(url, headers=None, timeout=None, json=None):
        nonlocal helium_hits
        calls.append(json["model"])
        if json["model"] == "gemini-4-helium":
            helium_hits += 1
            if helium_hits == 1:
                return rpm_429
        return _ok_resp({"ok": True})

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep") as sleep_mock:
        r1 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c1"}], quota_path=qfile)
        calls.clear()
        r2 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c2"}], quota_path=qfile)

    # First transient RPM 429 retries SAME model (Helium) after retryDelay+1s and succeeds!
    assert r1["model_used"] == "gemini-4-helium"
    sleep_mock.assert_any_call(3.0)
    # Helium is NOT locked out for candidate #2!
    assert r2["model_used"] == "gemini-4-helium"
    assert calls == ["gemini-4-helium"]


def test_all_three_daily_429_stops_without_classic_fallback(tmp_path, monkeypatch):
    from GameplayAutomation.tools import head_shorts_editor as editor

    _setup_env(monkeypatch)
    monkeypatch.setenv("LLM_OUTAGE_FALLBACK", "classic")
    monkeypatch.setenv("LLM_FALLBACK_ON_429", "false")
    daily_429 = _err_resp(429, {"error": {"code": 429, "message": "GenerateRequestsPerDayPerProjectPerModel"}})

    with patch("clipsurge.llm.httpx.post", return_value=daily_429), \
         patch("clipsurge.llm.time.sleep"):
        out = editor.evaluate_candidate(
            mode="coop_hindi",
            game="Far Cry 5",
            transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
            cache_dir=tmp_path / "cache",
            review_mode="api",
        )
        assert llm.all_models_exhausted("vision") is True

    assert out["status"] == "rate_limited"
    assert out["error_kind"] == "rate_limited"
    assert out["fallback_used"] is False


def test_all_5xx_classic_fallback_does_not_cache_and_keeps_bundle(tmp_path, monkeypatch):
    from GameplayAutomation.tools import audio_mix, content_modes, head_shorts_editor as editor

    _setup_env(monkeypatch)
    monkeypatch.setenv("LLM_OUTAGE_FALLBACK", "classic")
    cache_dir = tmp_path / "cache"
    review_dir = tmp_path / "review_queue"

    def fake_post(url, headers=None, timeout=None, json=None):
        code = {"gemini-4-helium": 502, "gemini-4-hydrogen": 503, "gemini-3.5-flash-lite": 504}[json["model"]]
        return _err_resp(code)

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        out = editor.evaluate_candidate(
            mode="coop_hindi",
            game="A Way Out",
            transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
            clip_id="outage-61",
            review_dir=review_dir,
            cache_dir=cache_dir,
            review_mode="api",
        )
    assert out["status"] == "fallback_classic"
    assert out["fallback_used"] is True
    assert out["error_kind"] == "outage_5xx"
    assert not cache_dir.exists() or not list(cache_dir.glob("*.json"))
    assert (review_dir / "outage-61" / "candidate.json").is_file()
    # Deterministic classic SFX floor adds hook whoosh + cut whoosh + peak impact
    fb_sfx = audio_mix.prepare_sfx_events([], mode=content_modes.COOP, seconds=22.0, cut_times=[10.5])
    assert len(fb_sfx) >= 2
    assert fb_sfx[0] == {"relative_sec": 0.05, "category": "transitions", "cue": "whoosh"}
    assert any(e["relative_sec"] == 10.42 and e["cue"] == "whoosh" for e in fb_sfx)
    assert any(e["category"] == "impact" for e in fb_sfx)


def test_all_5xx_skip_mode_fails_closed(tmp_path, monkeypatch):
    from GameplayAutomation.tools import head_shorts_editor as editor

    _setup_env(monkeypatch)
    monkeypatch.setenv("LLM_OUTAGE_FALLBACK", "skip")

    with patch("clipsurge.llm.httpx.post", return_value=_err_resp(503)), \
         patch("clipsurge.llm.time.sleep"):
        out = editor.evaluate_candidate(
            mode="coop_hindi",
            game="A Way Out",
            transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
            cache_dir=tmp_path / "cache",
            review_mode="api",
        )
    assert out["status"] == "unavailable"
    assert out["fallback_used"] is False


def test_auth_401_does_not_trigger_classic_fallback(tmp_path, monkeypatch):
    from GameplayAutomation.tools import head_shorts_editor as editor

    _setup_env(monkeypatch)
    monkeypatch.setenv("LLM_OUTAGE_FALLBACK", "classic")
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        return _err_resp(401)

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        out = editor.evaluate_candidate(
            mode="coop_hindi",
            game="A Way Out",
            transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
            cache_dir=tmp_path / "cache",
            review_mode="api",
        )
    assert out["status"] == "auth_error"
    assert out["fallback_used"] is False
    assert calls == ["gemini-4-helium"]


def test_circuit_breaker_trips_and_5xx_does_not_increment_rpd(tmp_path, monkeypatch):
    _setup_env(monkeypatch)
    qfile = tmp_path / "quota.json"
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        if json["model"] == "gemini-4-helium":
            return _err_resp(503)
        return _ok_resp({"ok": True})

    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), \
         patch("clipsurge.llm.time.sleep"):
        r1 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c1"}], quota_path=qfile)
        r2 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c2"}], quota_path=qfile)
        calls.clear()
        r3 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "c3"}], quota_path=qfile)

    assert r1["model_used"] == "gemini-4-hydrogen"
    assert r2["model_used"] == "gemini-4-hydrogen"
    assert r3["model_used"] == "gemini-4-hydrogen"
    # On candidate #3, Helium circuit breaker is open -> 0 HTTP calls to Helium!
    assert calls == ["gemini-4-hydrogen"]
    assert r3["attempts"][0]["status"] == "circuit_breaker_open"

    # RPD file counted ONLY the 3 completed HTTP 200 Hydrogen calls, NOT the 4 Helium 503s!
    quota = json.loads(qfile.read_text("utf-8"))
    assert quota["counts"].get("gemini-4-helium", 0) == 0
    assert quota["counts"]["gemini-4-hydrogen"] == 3
