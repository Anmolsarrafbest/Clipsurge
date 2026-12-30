from datetime import datetime, timedelta, timezone
import json
from unittest.mock import MagicMock, patch
import numpy as np

from GameplayAutomation.tools import moment_discovery as md
from clipsurge import llm


def test_surprise_suppresses_steady_noise_and_spikes_on_events():
    x = np.full(120, 10.0, dtype=np.float32)
    x += np.sin(np.arange(120) * 0.5) * 0.1  # steady engine/driving rumble
    x[60] = 25.0  # sudden explosion/crash
    s = md.surprise(x, win=90)
    assert float(np.median(s[:50])) < 0.05
    assert float(s[60]) > 0.8


def test_moment_score_coop_vs_solo_lag_and_killstreak():
    n = 60
    zeros = np.zeros(n, dtype=np.float32)

    # 1. Loud chatting alone while walking (voice only) -> 0.0 in 2-track mode!
    ml = zeros.copy(); ms = zeros.copy(); ml[10] = 1.0; ms[10] = 1.0
    sc_chat, _ = md.moment_score(onset_s=zeros, mic_loud_s=ml, mic_speech=ms, has_mic=True)
    assert float(sc_chat[10]) == 0.0

    # 2. Loud steady driving with no reaction (game only) -> 0.0 in 2-track mode!
    on = zeros.copy(); on[20] = 1.0
    sc_drive, _ = md.moment_score(onset_s=on, has_mic=True)
    assert float(sc_drive[20]) == 0.0

    # 3. Friend speech on Stream 0 suppresses onset from counting as gunfire!
    fs = zeros.copy(); fs[20] = 1.0
    sc_friend, ch_friend = md.moment_score(onset_s=on, friend_speech=fs, mic_loud_s=ml, mic_speech=ms, has_mic=True)
    assert float(ch_friend["game"][20]) < 0.3

    # 4. Explosion at t=30 + delayed laugh/scream at t=34 (+4s lag <= 5s fwd!) -> triggers!
    on2 = zeros.copy(); on2[30] = 0.9
    ml2 = zeros.copy(); ms2 = zeros.copy(); ml2[34] = 0.9; ms2[34] = 1.0
    sc_exp, _ = md.moment_score(onset_s=on2, mic_loud_s=ml2, mic_speech=ms2, has_mic=True)
    assert float(sc_exp[30]) >= 1.5

    # 5. Kill-streak override: 3 killfeed hits (>0.5) inside 10s rolling window -> >= 1.5
    kf = zeros.copy(); kf[40] = 0.7; kf[43] = 0.8; kf[46] = 0.9
    sc_ks, _ = md.moment_score(onset_s=zeros, killfeed=kf, has_mic=True)
    assert float(sc_ks[46]) >= 1.5

    # 6. 1-track muted-mic solo mode works without voice!
    red = zeros.copy(); red[50] = 0.85
    sc_solo, _ = md.moment_score(onset_s=zeros, red=red, has_mic=False)
    assert float(sc_solo[50]) >= 0.85


def test_triage_winners_and_duplicate_overlap():
    cands = {
        "C00": {"id": "C00", "peak_sec": 60.0, "local_score": 1.2},
        "C01": {"id": "C01", "peak_sec": 180.0, "local_score": 1.4},
        "C02": {"id": "C02", "peak_sec": 300.0, "local_score": 1.8},
        "C03": {"id": "C03", "peak_sec": 420.0, "local_score": 1.9},
    }
    raw = [
        {"id": "C00", "score": 7, "event": "combat", "payoff_visible": True, "what_happens": "Clutch"},
        {"id": "C01", "score": 9, "event": "crash_fail", "payoff_visible": True, "what_happens": "Chopper crash"},
        {"id": "C02", "score": 8, "event": "nothing", "payoff_visible": True, "what_happens": "Driving"},
        {"id": "C03", "score": 9, "event": "funny", "payoff_visible": False, "what_happens": "Offscreen"},
    ]
    w = md.winners(raw, cands, min_score=7)
    assert [x["id"] for x in w] == ["C01", "C00"]

    assert md.is_duplicate_overlap([(10.0, 20.0)], [[(16.0, 30.0)]], max_overlap=0.30) is True   # 4/10 = 40%
    assert md.is_duplicate_overlap([(10.0, 20.0)], [[(18.0, 30.0)]], max_overlap=0.30) is False  # 2/10 = 20%


def test_classify_429_rpm_retries_same_model_and_rpd_blocks_until_pacific_midnight(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL_FALLBACK_CHAIN", "gemini-4-helium,gemini-4-hydrogen,gemini-3.5-flash-lite")
    monkeypatch.setenv("LLM_MAX_REQUESTS_PER_RUN", "60")
    llm.reset_request_budget()
    qfile = tmp_path / "quota.json"

    # RPM 429 retries the SAME model up to 3 attempts and succeeds!
    rpm_resp = MagicMock(status_code=429)
    rpm_resp.json.return_value = {"error": {"code": 429, "message": "Rate limit", "details": [{"retryDelay": "4s"}]}}
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {"choices": [{"message": {"content": json.dumps({"ok": True})}}]}
    calls = []

    def fake_rpm(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        return rpm_resp if len(calls) < 3 else ok_resp

    with patch("clipsurge.llm.httpx.post", side_effect=fake_rpm), \
         patch("clipsurge.llm.time.sleep") as sleep_mock:
        res = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "x"}], quota_path=qfile)
    assert res["status"] == "ok" and res["model_used"] == "gemini-4-helium"
    assert calls == ["gemini-4-helium", "gemini-4-helium", "gemini-4-helium"]
    sleep_mock.assert_any_call(5.0)  # retryDelay (4s) + 1s

    # RPD 429 blocks until next midnight Pacific Time and fails over to Hydrogen!
    llm.reset_request_budget()
    rpd_resp = MagicMock(status_code=429)
    rpd_resp.json.return_value = {"error": {"details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel"}]}]}}
    calls.clear()

    def fake_rpd(url, headers=None, timeout=None, json=None):
        calls.append(json["model"])
        return rpd_resp if json["model"] == "gemini-4-helium" else ok_resp

    with patch("clipsurge.llm.httpx.post", side_effect=fake_rpd), \
         patch("clipsurge.llm.time.sleep"):
        res2 = llm.chat_multimodal_json_with_meta("sys", [{"type": "text", "text": "y"}], quota_path=qfile)
    assert res2["status"] == "ok" and res2["model_used"] == "gemini-4-hydrogen"
    saved_q = json.loads(qfile.read_text("utf-8"))
    assert "gemini-4-helium" in saved_q["blocked_until"]
    until = datetime.fromisoformat(saved_q["blocked_until"]["gemini-4-helium"].replace("Z", "+00:00"))
    assert until > datetime.now(timezone.utc) + timedelta(minutes=1)


def test_pick_short_diversity_and_expiration():
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    queue = [
        {"id": "same_game_same_src", "game": "Far Cry 5", "source_video": "fc5_a.mp4", "triage_score": 8,
         "created_at": (now - timedelta(days=1)).isoformat()},
        {"id": "diff_game_diff_src", "game": "Delta Force", "source_video": "df_b.mp4", "triage_score": 8,
         "created_at": (now - timedelta(days=1)).isoformat()},
        {"id": "stale_mediocre", "game": "Far Cry 5", "source_video": "old.mp4", "triage_score": 7,
         "created_at": (now - timedelta(days=25)).isoformat()},
        {"id": "old_banger", "game": "A Way Out", "source_video": "awo.mp4", "triage_score": 9,
         "created_at": (now - timedelta(days=40)).isoformat()},
    ]
    chosen, expired = md.pick_short(queue, games_today={"Far Cry 5"}, recent_sources=["fc5_a.mp4", "fc5_a.mp4"], now=now)
    assert [e["id"] for e in expired] == ["stale_mediocre"]
    # old_banger gets +2.0 age bonus and different game/source -> beats same_game_same_src and ties/beats fresh 8!
    assert chosen["id"] == "old_banger"


def test_surprise_300_q40_anchor_support_crash_rescue_and_long_fight_split():
    # 1. 2-minute firefight inside a 10-minute session stays elevated under win=300, q=40!
    x = np.full(600, 1.0, dtype=np.float32)
    x[200:320] = 10.0  # 120s continuous firefight
    s = md.surprise(x, win=300, q=40)
    assert float(np.median(s[210:310])) > 0.5
    assert float(np.median(s[:100])) < 0.05

    # 2. Footsteps (low game=0.2) + camera pan (high motion=0.9) -> REJECTED (no anchor)!
    n = 40
    z = np.zeros(n, dtype=np.float32)
    on_foot = z.copy(); on_foot[10] = 0.2
    mot_pan = z.copy(); mot_pan[10] = 0.9
    sc_fp, _ = md.moment_score(onset_s=on_foot, motion_s=mot_pan, has_mic=True)
    assert float(sc_fp[10]) == 0.0

    # 3. Single bright sky/HUD glare killfeed hit with game=0 -> gated out!
    kf_glare = z.copy(); kf_glare[15] = 0.9
    _, ch_glare = md.moment_score(onset_s=z, killfeed=kf_glare, has_mic=False)
    assert float(ch_glare["killfeed"][15]) == 0.0

    # 4. 1-track non-combat crash rescue: near(onset,1,1)>=0.8 & near(motion,1,1)>=0.8 -> floor 1.1!
    on_crash = z.copy(); on_crash[25] = 0.85
    mot_crash = z.copy(); mot_crash[26] = 0.85
    sc_crash, _ = md.moment_score(onset_s=on_crash, motion_s=mot_crash, has_mic=False)
    assert float(sc_crash[25]) >= 1.1

    # 5. Recursive >90s long-fight split yields multiple distinct candidates at quietest dip.
    scores = np.zeros(300, dtype=np.float32)
    scores[20:200] = 1.6  # 180s intense battle
    scores[105] = 1.15    # quietest internal dip >= 45s from both ends
    ch = {k: np.zeros(300, dtype=np.float32) for k in ("game", "voice", "screen", "killfeed", "friend_speech")}
    cands = md.discover_candidates(scores, ch, 300.0, threshold=1.1, gap_sec=8)
    assert len(cands) >= 2
    assert cands[0]["peak_sec"] != cands[1]["peak_sec"]


def test_shared_npz_signal_cache_decodes_only_once(tmp_path):
    from GameplayAutomation.tools import longform_condenser as lc
    vid = tmp_path / "Far Cry 5" / "session.mp4"
    vid.parent.mkdir(parents=True)
    vid.write_bytes(b"synthetic-bytes" * 50)
    cache_dir = tmp_path / "sigcache"
    decode_calls = {"audio": 0, "frames": 0}

    def fake_audio(src, stream_idx, start_s, dur_s):
        decode_calls["audio"] += 1
        return np.zeros(16000 * int(dur_s), dtype=np.float32)

    def fake_frames(src, start_s, end_s, fps=1.0, width=160, height=90):
        decode_calls["frames"] += 1
        n = max(1, int(end_s - start_s))
        return np.full((n, height, width, 3), 80, dtype=np.uint8)

    with patch.object(md, "_probe_media", return_value=(120.0, 2)), \
         patch.object(md, "_extract_audio_chunk_pcm", side_effect=fake_audio), \
         patch("GameplayAutomation.tools.clipsurge_edit.compute_baseline_sat", return_value=0.35), \
         patch("GameplayAutomation.tools.clipsurge_edit.sample_frames", side_effect=fake_frames):
        s1 = md.extract_or_load_signals(vid, has_mic=True, cache_dir=cache_dir)
        s2 = lc.extract_recording_signals(vid, game="Far Cry 5", has_mic=True, cache_dir=cache_dir)

    assert s1["cache_hit"] is False
    assert s2["cache_hit"] is True
    assert decode_calls == {"audio": 2, "frames": 1}  # decoded ONLY ONCE across both!


def test_triage_flash_lite_lock_missing_retry_payoff_present_deadline_and_queue_cap(tmp_path, monkeypatch):
    from GameplayAutomation.tools import away_out_queue as aoq, head_shorts_editor as editor

    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL_FALLBACK_CHAIN", "gemini-4-helium,gemini-4-hydrogen,gemini-3.5-flash-lite")
    monkeypatch.setenv("LLM_MODEL_SEARCH", "gemini-4-helium")  # even if misconfigured, triage MUST lock to flash-lite!
    llm.reset_request_budget()

    # 1. Triage locked strictly to flash-lite + stem-prefixed IDs + missing-ID retry + payoff_present!
    seen_models = []
    seen_prompts = []
    call_n = {"i": 0}

    def fake_post(url, headers=None, timeout=None, json=None):
        seen_models.append(json["model"])
        user_msg = json["messages"][1]["content"]
        seen_prompts.append(user_msg if isinstance(user_msg, str) else user_msg[0]["text"])
        call_n["i"] += 1
        r = MagicMock(status_code=200)
        if call_n["i"] == 1:
            # Return ONLY C00 (omit C01 to trigger retry!) with payoff_present=True
            payload = {"results": [{"id": "fc5_test__C00", "what_happens": "Voice joke", "event": "funny", "payoff_present": True, "score": 8}]}
        else:
            payload = {"results": [{"id": "fc5_test__C01", "what_happens": "Explosion", "event": "combat", "payoff_present": True, "score": 9}]}
        r.json.return_value = {"choices": [{"message": {"content": __import__("json").dumps(payload)}}]}
        return r

    batch = [
        {"id": "C00", "peak_sec": 30.0, "excerpt": "bhai lol"},
        {"id": "C01", "peak_sec": 90.0, "excerpt": "boom"},
    ]
    with patch("clipsurge.llm.httpx.post", side_effect=fake_post), patch("clipsurge.llm.time.sleep"):
        rows = editor.triage_candidates_batch(batch, game="Far Cry 5", video_path=tmp_path / "fc5_test.mp4")

    assert seen_models == ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"]
    assert "fc5_test__C00" in seen_prompts[0] and "fc5_test__C01" in seen_prompts[0]
    assert "fc5_test__C01" in seen_prompts[1] and "fc5_test__C00" not in seen_prompts[1]
    assert [r["id"] for r in rows] == ["C00", "C01"]
    winners = md.winners(rows, {c["id"]: c for c in batch}, min_score=7)
    assert [w["id"] for w in winners] == ["C01", "C00"]

    # 2. Quota deadline immediate defer: returns None instead of rolling into next model!
    llm.reset_request_budget()
    rpm_429 = MagicMock(status_code=429)
    rpm_429.json.return_value = {"error": {"code": 429, "message": "RPM", "retryDelay": "20s"}}
    called = []
    with patch("clipsurge.llm.httpx.post", side_effect=lambda *a, **k: (called.append(k["json"]["model"]), rpm_429)[1]), \
         patch("clipsurge.llm.time.time", return_value=1000.0):
        res_def = llm.chat_json_with_meta("sys", "hi", deadline=1005.0)
    assert res_def is None
    assert called == ["gemini-4-helium"]  # stopped immediately, never rolled to hydrogen!

    # 3. MAX_SHORTS_QUEUE_SIZE=30 pruning drops lowest score < 8 and preserves bangers >= 8!
    monkeypatch.setenv("MAX_SHORTS_QUEUE_SIZE", "30")
    monkeypatch.setattr(aoq, "QUEUE", tmp_path / "q")
    q_rows = {}
    for i in range(32):
        name = f"{i:02d}-clip.mp4"
        day = "2026-12-29"
        f = aoq.QUEUE / day / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"mp4")
        sc = 5 if i < 2 else (9 if i < 20 else 7)
        q_rows[name] = {"status": "queued", "date": day, "triage_score": sc, "created_at": f"2026-12-{(i%28)+1:02d}T00:00:00Z"}
    pruned = aoq.prune_queue_cap(q_rows)
    assert pruned == 2
    assert q_rows["00-clip.mp4"]["status"] == "expired"
    assert q_rows["01-clip.mp4"]["status"] == "expired"
    assert (aoq.QUEUE / "2026-12-29" / "00-clip.mp4").read_bytes() == b"mp4"
    assert sum(r["status"] == "queued" for r in q_rows.values()) == 30
