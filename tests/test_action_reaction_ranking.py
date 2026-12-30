from pathlib import Path
from unittest.mock import patch

from GameplayAutomation.tools import coop_candidates, shadowplay_coop_reels as scr
from clipsurge import llm


def _make_spread_segments(count: int, step_sec: float = 240.0, text: str = "bhai arre mar bhag gaya boom!"):
    segs = []
    for i in range(count):
        base = 60.0 + i * step_sec
        segs.append({"start": base, "end": base + 5.0, "text": text})
        segs.append({"start": base + 6.0, "end": base + 12.0, "text": text})
    return segs


def test_60min_recording_evaluates_up_to_8_candidates_not_2(tmp_path):
    src = tmp_path / "fc5_60m.mp4"
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    segs = _make_spread_segments(12, step_sec=260.0)
    reject_ev = {
        "status": "ok",
        "decision": "REJECT",
        "result": {"decision": "REJECT", "reject_reason": "Not chaotic enough"},
    }
    assert coop_candidates.candidate_limits(3600.0) == (8, 2)
    assert coop_candidates.candidate_limits(4800.0) == (10, 3)
    assert coop_candidates.candidate_limits(600.0) == (3, 2)

    with patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav)}), \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=3600.0), \
         patch("clipsurge.llm.all_models_exhausted", return_value=False), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", return_value=reject_ev) as eval_mock:
        data = coop_candidates.stage_shadowplay_candidates(
            src, "Far Cry 5", tmp_path / "out",
            intake_stream={"audio_index": 1, "classification": "ok", "recommended_gain_db": 0.0},
            use_llm=True, review_dir=tmp_path / "rq",
        )

    assert eval_mock.call_count == 8
    summary = data["evaluation_summary"]
    assert summary["max_llm_candidates"] == 8
    assert summary["evaluated"] == 8
    assert summary["approved"] == 0
    assert summary["stopped_early"] is False
    for cand in data["candidates"]:
        for key in ("action_score", "voice_score", "motion_score", "total_score"):
            assert key in cand


def test_early_stop_halts_after_2_approvals(tmp_path):
    src = tmp_path / "fc5_60m.mp4"
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    segs = _make_spread_segments(10, step_sec=260.0)
    approve_ev = {
        "status": "ok",
        "decision": "APPROVE",
        "result": {"decision": "APPROVE", "top_hook_text": "Scene ho gaya", "segments": [{"start_sec": 60.0, "end_sec": 84.0}]},
    }

    with patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav)}), \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=3600.0), \
         patch("clipsurge.llm.all_models_exhausted", return_value=False), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", return_value=approve_ev) as eval_mock:
        data = coop_candidates.stage_shadowplay_candidates(
            src, "Far Cry 5", tmp_path / "out",
            intake_stream={"audio_index": 1, "classification": "ok", "recommended_gain_db": 0.0},
            use_llm=True, review_dir=tmp_path / "rq",
        )

    assert eval_mock.call_count == 2
    assert data["evaluation_summary"]["approved"] == 2
    assert data["evaluation_summary"]["evaluated"] == 2
    assert data["evaluation_summary"]["stopped_early"] is True


def test_action_window_outranks_calm_monotone_driving_window(tmp_path):
    src = tmp_path / "fc5.mp4"
    src.write_bytes(b"x" * 2048)
    calm_segs = [
        {"start": 60.0, "end": 66.0, "text": "map waypoint mark auto drive driving straight walking search menu"},
        {"start": 67.0, "end": 75.0, "text": "raasta chalte dheere driving straight waypoint mark map settings"},
    ]
    action_segs = [
        {"start": 400.0, "end": 405.0, "text": "bhai arre bhaag!"},
        {"start": 406.0, "end": 412.0, "text": "boom fata gaya dead wtf haha!"},
    ]
    segs = calm_segs + action_segs

    def fake_action(cand):
        return 9.2 if cand["start"] >= 350 else 1.5

    def fake_voice(cand):
        return 8.8 if cand["start"] >= 350 else 1.0

    def fake_motion(cand):
        return 8.5 if cand["start"] >= 350 else 2.0

    ranked = scr.score_action_reaction_windows(
        src, segs, 1200.0,
        pool_size=10, min_spacing_sec=150.0, motion_top_n=10,
        action_fn=fake_action, voice_audio_fn=fake_voice, motion_fn=fake_motion,
    )

    assert len(ranked) == 2
    assert ranked[0]["start"] >= 350.0
    assert ranked[0]["total_score"] > ranked[1]["total_score"]
    assert ranked[0]["action_score"] == 9.2
    assert ranked[0]["voice_score"] == 8.8
    assert ranked[0]["motion_score"] == 8.5


def test_minimum_timeline_spacing_prevents_clustering(tmp_path):
    src = tmp_path / "fc5.mp4"
    src.write_bytes(b"x" * 2048)
    # 5 speech clusters all within 120 seconds, plus one 300 seconds later
    segs = []
    for base in (30.0, 55.0, 80.0, 105.0, 130.0, 380.0, 620.0):
        segs.append({"start": base, "end": base + 5.0, "text": "bhai arre dekh mar bhaag!"})
        segs.append({"start": base + 6.0, "end": base + 12.0, "text": "boom fata gaya dead!"})

    ranked = scr.score_action_reaction_windows(
        src, segs, 900.0,
        pool_size=10, min_spacing_sec=150.0, motion_top_n=10,
        action_fn=lambda c: 5.0, voice_audio_fn=lambda c: 5.0, motion_fn=lambda c: 5.0,
    )

    starts = sorted(c["start"] for c in ranked)
    assert len(starts) >= 3
    for a, b in zip(starts, starts[1:]):
        assert b - a >= 150.0


def test_exhausted_daily_quota_stops_without_calling_gemini(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MODEL_FALLBACK_CHAIN", "gemini-4-helium,gemini-4-hydrogen,gemini-3.5-flash-lite")
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    llm.reset_request_budget()
    # Mark all 3 models exhausted via in-memory real HTTP 429 state (NOT llm_quota.json counts).
    llm._daily_exhausted_models.update(
        dict.fromkeys(("gemini-4-helium", "gemini-4-hydrogen", "gemini-3.5-flash-lite"), float("inf"))
    )
    assert llm.all_models_exhausted("vision") is True

    src = tmp_path / "fc5_60m.mp4"
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    segs = _make_spread_segments(5, step_sec=260.0)

    with patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav)}), \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=3600.0), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate") as eval_mock:
        data = coop_candidates.stage_shadowplay_candidates(
            src, "Far Cry 5", tmp_path / "out",
            intake_stream={"audio_index": 1, "classification": "ok", "recommended_gain_db": 0.0},
            use_llm=True, review_dir=tmp_path / "rq",
        )

    eval_mock.assert_not_called()
    assert data["evaluation_summary"]["quota_exhausted"] is True
    assert data["evaluation_summary"]["evaluated"] == 0


def test_reject_1_to_6_then_rate_limit_7_stops_with_zero_fallbacks(tmp_path):
    src = tmp_path / "fc5_60m.mp4"
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    segs = _make_spread_segments(10, step_sec=260.0)
    reject_ev = {
        "status": "ok",
        "decision": "REJECT",
        "result": {"decision": "REJECT", "reject_reason": "Calm travel"},
    }
    rl_ev = {
        "status": "rate_limited",
        "error_kind": "rate_limited",
        "fallback_used": False,
        "decision": None,
        "reason": "LLM_MAX_REQUESTS_PER_RUN limit reached",
    }
    outcomes = [reject_ev] * 6 + [rl_ev] + [reject_ev] * 3

    with patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav)}), \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=3600.0), \
         patch("clipsurge.llm.all_models_exhausted", return_value=False), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", side_effect=outcomes) as eval_mock:
        data = coop_candidates.stage_shadowplay_candidates(
            src, "Far Cry 5", tmp_path / "out",
            intake_stream={"audio_index": 1, "classification": "ok", "recommended_gain_db": 0.0},
            use_llm=True, review_dir=tmp_path / "rq",
        )

    assert eval_mock.call_count == 7
    summary = data["evaluation_summary"]
    assert summary["rate_limited"] is True
    assert summary["outage_fallbacks"] == 0
    assert summary["approved"] == 0
    # Zero candidates may be flagged fallback_used on rate limit / quota exhaustion.
    assert not any((c.get("editorial") or {}).get("fallback_used") for c in data["candidates"])


def test_503_outage_caps_fallbacks_at_target_top_ranked(tmp_path):
    src = tmp_path / "fc5_60m.mp4"
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    segs = _make_spread_segments(10, step_sec=260.0)
    outage_ev = {
        "status": "fallback_classic",
        "error_kind": "outage_5xx",
        "fallback_used": True,
        "fallback_reason": "All LLM models returned 502/503/504 or outage",
        "decision": None,
        "attempts": [],
    }

    with patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav)}), \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=3600.0), \
         patch("clipsurge.llm.all_models_exhausted", return_value=False), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", return_value=outage_ev) as eval_mock:
        data = coop_candidates.stage_shadowplay_candidates(
            src, "Far Cry 5", tmp_path / "out",
            intake_stream={"audio_index": 1, "classification": "ok", "recommended_gain_db": 0.0},
            use_llm=True, review_dir=tmp_path / "rq",
        )

    assert eval_mock.call_count == 2
    assert data["evaluation_summary"]["outage_fallbacks"] == 2
    fb_ranks = [c["rank_index"] for c in data["candidates"] if (c.get("editorial") or {}).get("fallback_used")]
    assert fb_ranks == [0, 1]


def test_coop_rubric_approves_7_score_hook_6_and_rejects_static_menu():
    from GameplayAutomation.tools import head_shorts_editor as editor
    combat_crash = {
        "mode": "coop_hindi",
        "game": "Far Cry 5",
        "decision": "APPROVE",
        "reject_reason": None,
        "scores": {
            "hook_0_to_2s": 6,
            "visual_clarity_muted": 7,
            "pacing_brevity": 8,
            "replay_or_comment_bait": 7,
            "overall_score": 7.0,
        },
        "estimated_final_duration_sec": 22.0,
        "visual_peak": {
            "action_starts": "00:10.0",
            "peak_timestamp": "00:18.0",
            "description": "Helicopter crashes into lake during shootout",
        },
        "segments": [{"start": "00:08.5", "end": "00:30.5", "purpose": "hook", "camera_mode": "wide_dynamic"}],
        "top_hook_text": "Chopper seedha lake mein gaya bhai",
        "silent_callouts": [],
        "youtube_title": "Chopper Seedha Lake Mein Gaya",
        "youtube_description": "Pilot kaun tha bhai?\n\n#FarCry5 #HindiGaming #Shorts",
        "hashtags": ["#FarCry5", "#HindiGaming", "#Shorts"],
    }
    res_ok = editor.validate_decision(combat_crash, mode="coop_hindi", game="Far Cry 5", source_duration=120.0)
    assert res_ok["decision"] == "APPROVE"
    assert res_ok["scores"]["overall_score"] == 7.0

    menu_clip = {
        **combat_crash,
        "decision": "REJECT",
        "reject_reason": "Static map menu and quiet looting",
        "scores": {"hook_0_to_2s": 2, "visual_clarity_muted": 3, "pacing_brevity": 3, "replay_or_comment_bait": 2, "overall_score": 2.5},
    }
    res_no = editor.validate_decision(menu_clip, mode="coop_hindi", game="Far Cry 5", source_duration=120.0)
    assert res_no["decision"] == "REJECT"


def test_static_low_motion_scene_gets_penalized(tmp_path):
    src = tmp_path / "fc5.mp4"
    src.write_bytes(b"x" * 2048)
    segs = [
        {"start": 60.0, "end": 65.0, "text": "bhai map waypoint pause loot give up cling to life!"},
        {"start": 66.0, "end": 72.0, "text": "inventory menu loading respawn store shop!"},
        {"start": 400.0, "end": 405.0, "text": "bhai arre bhaag boom!"},
        {"start": 406.0, "end": 412.0, "text": "chopper crash mar gaya!"},
    ]
    ranked = scr.score_action_reaction_windows(
        src, segs, 1200.0,
        pool_size=10, min_spacing_sec=150.0, motion_top_n=10,
        action_fn=lambda c: 8.5 if c["start"] >= 350 else 2.0,
        voice_audio_fn=lambda c: 7.0,
        motion_fn=lambda c: 8.0 if c["start"] >= 350 else 1.2,
    )
    assert len(ranked) == 2
    assert ranked[0]["start"] >= 350.0
    assert ranked[0]["static_penalty"] is False
    assert ranked[1]["static_penalty"] is True
