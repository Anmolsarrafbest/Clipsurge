import json
from pathlib import Path
from unittest.mock import patch

import pytest

from GameplayAutomation import run_gameplay
from GameplayAutomation.tools import (
    coop_candidates,
    head_shorts_editor as editor,
    publication_gate,
    short_titles,
    youtube_upload,
)
from clipsurge import analyze


def _valid_coop_payload(**overrides):
    data = {
        "mode": "coop_hindi",
        "game": "A Way Out",
        "decision": "APPROVE",
        "reject_reason": None,
        "scores": {
            "hook_0_to_2s": 9,
            "visual_clarity_muted": 8,
            "pacing_brevity": 9,
            "replay_or_comment_bait": 8,
            "overall_score": 8.5,
        },
        "estimated_final_duration_sec": 22.0,
        "visual_peak": {
            "action_starts": "00:10.5",
            "peak_timestamp": "00:28.0",
            "description": "Both players crash through the jail door in split-screen",
        },
        "segments": [
            {"start": "00:10.0", "end": "00:22.0", "purpose": "hook", "camera_mode": "single_player_focus"},
            {"start": "00:25.0", "end": "00:35.0", "purpose": "punchline", "camera_mode": "stacked_split"},
        ],
        "top_hook_text": "Dost ko chhod ke bhaag gaya",
        "silent_callouts": [],
        "youtube_title": "Bhai Stealth 2 Second Mein Khatam",
        "youtube_description": "Stealth bola tha aur poora jail jaag gaya. Tumhare dost bhi aise hain?\n\n#AWayOut #HindiGaming #Shorts",
        "hashtags": ["#AWayOut", "#HindiGaming", "#Shorts"],
    }
    data.update(overrides)
    return data


def _valid_solo_payload(**overrides):
    data = {
        "mode": "solo_silent",
        "game": "Delta Force",
        "decision": "APPROVE",
        "reject_reason": None,
        "scores": {
            "hook_0_to_2s": 9,
            "visual_clarity_muted": 9,
            "pacing_brevity": 8,
            "replay_or_comment_bait": 8,
            "overall_score": 8.5,
        },
        "estimated_final_duration_sec": 12.5,
        "visual_peak": {
            "action_starts": "01:02.5",
            "peak_timestamp": "01:09.0",
            "description": "Tank shell hits enemy chopper mid-air",
        },
        "segments": [
            {"start": "01:02.0", "end": "01:14.5", "purpose": "hook", "camera_mode": "center_crop"},
        ],
        "top_hook_text": "Chopper 1 second mein gayab",
        "silent_callouts": [
            {"relative_start_sec": 3.2, "relative_end_sec": 4.5, "text": "Pehla gaya"},
            {"relative_start_sec": 7.8, "relative_end_sec": 9.2, "text": "Bhai pura wipe"},
        ],
        "youtube_title": "Tank Se Chopper 1 Second Mein Gayab #Shorts",
        "youtube_description": "Warfare lobby mein chopper ne galti kar di. Sahi shot tha?\n\n#DeltaForce #HindiGaming #Shorts",
        "hashtags": ["#DeltaForce", "#HindiGaming", "#Shorts"],
    }
    data.update(overrides)
    return data


def test_system_prompt_contains_core_contract():
    for phrase in (
        "Path B: Unified Indian Hinglish Gaming",
        "coop_hindi",
        "solo_silent",
        "18–28 seconds (hard cap: 32s)",
        "10–16 seconds (hard cap: 18s)",
        "NEVER write hooks about extraction, loot, or Operations mode",
        "overall_score < 6.8",
        "hook_0_to_2s < 6",
        "overall_score < 7.5",
        "hook_0_to_2s < 7",
        "top_hook_text",
        "silent_callouts",
        "split_screen_windows",
    ):
        assert phrase in editor.SYSTEM_PROMPT


def test_timecode_round_trip_and_invalid():
    assert editor.parse_timecode("01:02.5") == 62.5
    assert editor.parse_timecode("01:02:03.2") == 3723.2
    assert editor.parse_timecode(12.3456) == 12.346
    assert editor.parse_timecode("15.5") == 15.5
    assert editor.format_timecode(62.5) == "01:02.5"
    for bad in ("-1", "01:75.0", "01:02:99.0", "abc", True, None, float("nan"), -2.0):
        with pytest.raises(ValueError):
            editor.parse_timecode(bad)


def test_validate_approves_coop_and_solo_with_metadata_normalization():
    coop = editor.validate_decision(_valid_coop_payload(), mode="coop_hindi", game="A Way Out", source_duration=60.0)
    assert coop["decision"] == "APPROVE"
    assert coop["estimated_final_duration_sec"] == 22.0
    assert coop["hashtags"] == ["#AWayOut", "#HindiGaming", "#Shorts"]
    assert coop["youtube_description"].endswith("\n\n#AWayOut #HindiGaming #Shorts")
    assert "#" not in coop["youtube_title"]
    assert len(coop["youtube_title"]) <= 54

    solo = editor.validate_decision(_valid_solo_payload(), mode="solo_silent", game="Delta Force", source_duration=120.0)
    assert solo["decision"] == "APPROVE"
    assert solo["estimated_final_duration_sec"] == 12.5
    assert "#" not in solo["youtube_title"]
    assert len(solo["youtube_title"]) < 55
    assert solo["hashtags"] == ["#DeltaForce", "#HindiGaming", "#Shorts"]
    assert len(solo["silent_callouts"]) == 2


def test_validate_recomputes_score_and_enforces_hook_gate():
    lying_avg = _valid_coop_payload(scores={
        "hook_0_to_2s": 7, "visual_clarity_muted": 7, "pacing_brevity": 6, "replay_or_comment_bait": 6,
        "overall_score": 9.5,
    })
    res = editor.validate_decision(lying_avg, mode="coop_hindi", game="A Way Out")
    assert res["decision"] == "REJECT"
    assert res["scores"]["overall_score"] == 6.5

    weak_hook = _valid_coop_payload(scores={
        "hook_0_to_2s": 5, "visual_clarity_muted": 10, "pacing_brevity": 10, "replay_or_comment_bait": 10,
        "overall_score": 8.75,
    })
    res2 = editor.validate_decision(weak_hook, mode="coop_hindi", game="A Way Out")
    assert res2["decision"] == "REJECT"
    assert "hook_0_to_2s" in res2["reject_reason"]

    # Calibrated solo_silent stays strict at >= 7.5 and hook >= 7
    weak_solo = _valid_solo_payload(scores={
        "hook_0_to_2s": 7, "visual_clarity_muted": 7, "pacing_brevity": 7, "replay_or_comment_bait": 7,
        "overall_score": 7.0,
    })
    res3 = editor.validate_decision(weak_solo, mode="solo_silent", game="Delta Force", source_duration=120.0)
    assert res3["decision"] == "REJECT"
    assert res3["scores"]["overall_score"] == 7.0


@pytest.mark.parametrize("mode,game,segs,est", [
    ("coop_hindi", "A Way Out", [{"start": "00:00.0", "end": "00:15.0", "purpose": "hook", "camera_mode": "single_player_focus"}], 15.0),
    ("coop_hindi", "A Way Out", [{"start": "00:00.0", "end": "00:33.0", "purpose": "hook", "camera_mode": "single_player_focus"}], 33.0),
    ("coop_hindi", "A Way Out", [{"start": "00:00.0", "end": "00:22.0", "purpose": "hook", "camera_mode": "single_player_focus"}], 35.0),
    ("solo_silent", "Delta Force", [{"start": "00:00.0", "end": "00:09.0", "purpose": "hook", "camera_mode": "center_crop"}], 9.0),
    ("solo_silent", "Delta Force", [{"start": "00:00.0", "end": "00:19.0", "purpose": "hook", "camera_mode": "center_crop"}], 19.0),
])
def test_validate_enforces_duration_bounds(mode, game, segs, est):
    base = _valid_coop_payload() if mode == "coop_hindi" else _valid_solo_payload()
    base["segments"] = segs
    base["estimated_final_duration_sec"] = est
    base["visual_peak"] = {"action_starts": "00:00.5", "peak_timestamp": "00:04.0", "description": "Action peak frame"}
    res = editor.validate_decision(base, mode=mode, game=game)
    assert res["decision"] == "REJECT"


def test_validate_rejects_bad_segments_cameras_hooks_and_callouts():
    overlap = _valid_coop_payload(segments=[
        {"start": "00:10.0", "end": "00:25.0", "purpose": "hook", "camera_mode": "single_player_focus"},
        {"start": "00:24.0", "end": "00:32.0", "purpose": "punchline", "camera_mode": "single_player_focus"},
    ])
    assert editor.validate_decision(overlap, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"

    oob = _valid_solo_payload()
    assert editor.validate_decision(oob, mode="solo_silent", game="Delta Force", source_duration=60.0)["decision"] == "REJECT"

    bad_cam = _valid_solo_payload(segments=[
        {"start": "00:00.0", "end": "00:12.0", "purpose": "hook", "camera_mode": "stacked_split"},
    ])
    assert editor.validate_decision(bad_cam, mode="solo_silent", game="Delta Force")["decision"] == "REJECT"

    coop_callout = _valid_coop_payload(silent_callouts=[{"relative_start_sec": 1.0, "relative_end_sec": 2.0, "text": "Oh bhai"}])
    assert editor.validate_decision(coop_callout, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"

    too_many = _valid_solo_payload(silent_callouts=[
        {"relative_start_sec": 1.0, "relative_end_sec": 2.0, "text": "Ek gaya"},
        {"relative_start_sec": 3.0, "relative_end_sec": 4.0, "text": "Do gaya"},
        {"relative_start_sec": 5.0, "relative_end_sec": 6.0, "text": "Teen gaya"},
    ])
    assert editor.validate_decision(too_many, mode="solo_silent", game="Delta Force")["decision"] == "REJECT"

    late_callout = _valid_solo_payload(silent_callouts=[{"relative_start_sec": 10.0, "relative_end_sec": 14.0, "text": "Late"}])
    assert editor.validate_decision(late_callout, mode="solo_silent", game="Delta Force")["decision"] == "REJECT"

    hash_hook = _valid_coop_payload(top_hook_text="Bhai #funny scene ho gaya")
    assert editor.validate_decision(hash_hook, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"

    long_hook = _valid_coop_payload(top_hook_text="Ye ek bahut hi zyada lamba hook text hai bhai")
    assert editor.validate_decision(long_hook, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"


@pytest.mark.parametrize("field,value", [
    ("top_hook_text", "Operations mein pura wipe"),
    ("youtube_title", "Extraction Se Pehle Scene"),
    ("youtube_description", "Zero Dam loot mil gaya"),
    ("silent_callouts", [{"relative_start_sec": 1.0, "relative_end_sec": 2.5, "text": "Extract ho gaya"}]),
])
def test_validate_and_short_titles_reject_delta_force_operations(field, value):
    payload = _valid_solo_payload(**{field: value})
    res = editor.validate_decision(payload, mode="solo_silent", game="Delta Force")
    assert res["decision"] == "REJECT"
    assert "Warfare only" in res["reject_reason"]

    for bad in ("Operations squad wipe", "Extraction clutch", "Extract kar liya", "Zero Dam rush", "Layali Grove", "Brakkesh", "Space City"):
        with pytest.raises(ValueError, match="Warfare only"):
            short_titles.format_title("Delta Force", bad)
        with pytest.raises(ValueError, match="Warfare only"):
            short_titles.short_description("", "Delta Force", {"description": bad})


def test_evaluate_candidate_offline_and_cache(tmp_path):
    with patch("clipsurge.llm.model_id", return_value=None):
        off = editor.evaluate_candidate(mode="coop_hindi", game="A Way Out", cache_dir=tmp_path)
    assert off["status"] == "unavailable"
    assert off["decision"] is None

    calls = []

    def fake_llm(sys_prompt, user_msg):
        calls.append((sys_prompt, user_msg))
        return _valid_coop_payload()

    first = editor.evaluate_candidate(
        mode="coop_hindi", game="A Way Out",
        transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai bhaag"}],
        cache_dir=tmp_path, llm_call=fake_llm,
    )
    second = editor.evaluate_candidate(
        mode="coop_hindi", game="A Way Out",
        transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai bhaag"}],
        cache_dir=tmp_path, llm_call=fake_llm,
    )
    assert first["status"] == "ok" and first["cached"] is False and first["decision"] == "APPROVE"
    assert second["status"] == "ok" and second["cached"] is True and second["decision"] == "APPROVE"
    assert len(calls) == 1
    assert calls[0][0] == editor._active_system_prompt()
    assert "AVAILABLE SFX KEYS ON DISK:" in calls[0][0]


def test_coop_candidates_stage_use_llm_keeps_unreviewed(tmp_path):
    words = [(i, i + 0.4, "mic" if i % 2 else "friend", "bhai!") for i in range(44)]
    out_dir = tmp_path / "stage"
    fake_ev = {"status": "ok", "result": editor.validate_decision(_valid_coop_payload(), mode="coop_hindi", game="A Way Out")}
    with patch("GameplayAutomation.tools.voice_analysis.transcribe", return_value=words), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", return_value=fake_ev) as mocked:
        coop_candidates.stage(tmp_path / "src.mp4", "A Way Out", {"mic": 1, "friend": 2}, out_dir, use_llm=True)
    saved = json.loads((out_dir / "candidates.json").read_text("utf-8"))
    assert saved["reviewed"] is False
    assert saved["candidates"]
    assert saved["candidates"][0]["editorial"]["decision"] == "APPROVE"
    mocked.assert_called()


def test_analyze_llm_rate_path_b_uses_s_and_e_keys():
    # tests/conftest.py stubs analyze._llm_rate globally; call _llm_rate_path_b directly.
    cands = [{"s": 10.0, "e": 32.0, "text": "bhai bhaag", "visual": "car crash"}]
    fake_ev = {"status": "ok", "result": editor.validate_decision(_valid_coop_payload(), mode="coop_hindi", game="A Way Out")}
    seen = {}

    def fake_eval(**kwargs):
        seen.update(kwargs)
        return fake_ev

    with patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", side_effect=fake_eval):
        rated = analyze._llm_rate_path_b(cands, "gaming", lambda _m: None, {"content_mode": "coop_hindi", "game": "A Way Out"})
    assert seen["transcript_segments"] == [{"start": 10.0, "end": 32.0, "text": "bhai bhaag"}]
    assert seen["frame_notes"] == ["car crash"]
    assert rated[0]["score"] == 85
    assert rated[0]["hashtags"] == ["#AWayOut", "#HindiGaming", "#Shorts"]


def test_youtube_upload_isolates_state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_SHORTS_PER_DAY", "1")
    reel = tmp_path / "short.mp4"
    reel.write_bytes(b"mp4-bytes")
    iso_state = tmp_path / "state"
    iso_state.mkdir()
    probe = {
        "format": {"duration": "12.0", "tags": {"comment": "path-b-v1 solo_silent"}},
        "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920, "avg_frame_rate": "60/1", "duration": "12.0"},
            {"codec_type": "audio", "duration": "12.0"},
        ],
    }

    class FakeClient:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def videos(self): return self
        def insert(self, **_kw): return object()

    with patch.object(youtube_upload.vertical_renderer, "probe", return_value=probe), \
         patch.object(youtube_upload, "MediaFileUpload"), \
         patch.object(youtube_upload, "_client", return_value=FakeClient()), \
         patch.object(youtube_upload, "send_video", return_value="vid123"):
        vid = youtube_upload.upload(reel, "Delta Force", "public", state_dir=iso_state)
    assert vid == "vid123"
    assert (iso_state / "short-slots.sqlite").is_file()
    assert not publication_gate.available("nightly", iso_state)
    with pytest.raises(publication_gate.Held):
        publication_gate.claim(reel, "priority", iso_state)


def test_upload_priority_now_holds_forbidden_delta_force_without_claiming_slot(tmp_path, capsys):
    root = tmp_path / "exports" / "Delta-Force" / "Shorts"
    root.mkdir(parents=True)
    vid = root / "01-ops.mp4"
    vid.write_bytes(b"fake")
    (root / "source.json").write_text(json.dumps({
        "game": "Delta Force",
        "title": "Bhai Operations Extraction Wipe",
        "description": "Zero Dam scene",
    }), encoding="utf-8")
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    class FakeHttp:
        pass

    class FakeClient:
        def __init__(self): self._http = FakeHttp()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    with patch.object(run_gameplay, "ROOT", tmp_path / "GameplayAutomation"), \
         patch.object(youtube_upload, "ready", return_value=True), \
         patch.object(youtube_upload, "_client", return_value=FakeClient()), \
         patch.object(run_gameplay, "read_channel_uploads", return_value=[]), \
         patch.object(run_gameplay, "upload_exclusions", return_value=(set(), set(), set(), lambda *a: False)), \
         patch.object(run_gameplay.channel_uploads, "reconcile", return_value=False), \
         patch.object(run_gameplay.channel_uploads, "match", return_value=None):
        (tmp_path / "GameplayAutomation").mkdir()
        (tmp_path / "GameplayAutomation" / "config.json").write_text("{}", encoding="utf-8")
        rc = run_gameplay.upload_priority_now([vid], state_dir)

    assert rc == 0
    out = capsys.readouterr().out
    assert "Short held (invalid title)" in out
    assert publication_gate.available("priority", state_dir)


def test_visual_peak_required_before_segments_and_blocks_short61_failure():
    # Schema must require visual_peak (with MM:SS.s fields) BEFORE segments.
    assert editor.SYSTEM_PROMPT.index('"visual_peak"') < editor.SYSTEM_PROMPT.index('"segments"')
    assert '"action_starts": "MM:SS.s"' in editor.SYSTEM_PROMPT
    assert '"peak_timestamp": "MM:SS.s"' in editor.SYSTEM_PROMPT

    # 1. Missing visual_peak -> REJECT
    missing = _valid_coop_payload()
    missing.pop("visual_peak", None)
    res_missing = editor.validate_decision(missing, mode="coop_hindi", game="A Way Out")
    assert res_missing["decision"] == "REJECT"
    assert "visual_peak" in res_missing["reject_reason"]

    # 2. Colon-less MMSS.s float (1915.5 -> 19:15.5 = 1155.5s) normalized safely inside window
    assert editor.parse_peak_timecode(1915.5, window_start=1133.7, window_end=1167.9) == 1155.5

    # 3. Lazy first-tile lead-in auto-salvages via front-trim and shifts sfx_events accordingly
    lazy_lead = _valid_coop_payload(
        visual_peak={
            "action_starts": "00:14.0",
            "peak_timestamp": "00:29.0",
            "description": "Truck launches off log ramp and flips upside down",
        },
        segments=[
            {"start": "00:08.0", "end": "00:34.0", "purpose": "hook", "camera_mode": "stacked_split"},
        ],
        estimated_final_duration_sec=26.0,
        sfx_events=[{"relative_sec": 21.0, "category": "impact", "cue": "thud"}],
    )
    res_salvaged = editor.validate_decision(
        lazy_lead, mode="coop_hindi", game="A Way Out", window_start=8.0, window_end=35.0
    )
    assert res_salvaged["decision"] == "APPROVE"
    # Front-trimmed from 8.0s to max(8.0, 14.0 - 2.0) = 12.0s (4.0s removed)
    assert res_salvaged["segments"][0]["start_sec"] == 12.0
    assert res_salvaged["estimated_final_duration_sec"] == 22.0
    assert res_salvaged["visual_peak"]["auto_trimmed_lead_sec"] == 4.0
    assert res_salvaged["visual_peak"]["peak_relative_sec"] == 17.0
    assert res_salvaged["sfx_events"][0]["relative_sec"] == 17.0

    # 4. Deleted middle cuts out peak_timestamp (19:12.4) -> REJECT
    cut_peak = _valid_coop_payload(
        visual_peak={
            "action_starts": "18:55.0",
            "peak_timestamp": "19:12.4",
            "description": "Truck launches off the log ramp",
        },
        segments=[
            {"start": "18:53.7", "end": "19:04.0", "purpose": "hook", "camera_mode": "stacked_split"},
            {"start": "19:15.5", "end": "19:27.9", "purpose": "punchline", "camera_mode": "stacked_split"},
        ],
        estimated_final_duration_sec=22.7,
    )
    res_cut = editor.validate_decision(cut_peak, mode="coop_hindi", game="A Way Out")
    assert res_cut["decision"] == "REJECT"
    assert "omit visual_peak" in res_cut["reject_reason"]

    # 5. Impact thud at 4.5s when peak is at 14.0s in edited timeline -> REJECT
    bad_sfx = _valid_coop_payload(
        visual_peak={
            "action_starts": "00:10.5",
            "peak_timestamp": "00:27.0",
            "description": "Truck upside down mid-air",
        },
        sfx_events=[{"relative_sec": 4.5, "category": "impact", "cue": "thud"}],
    )
    res_sfx = editor.validate_decision(bad_sfx, mode="coop_hindi", game="A Way Out")
    assert res_sfx["decision"] == "REJECT"
    assert "impact" in res_sfx["reject_reason"]

    # 6. Valid peak + tight lead-in + aligned impact SFX -> APPROVE with computed peak_relative_sec
    good = _valid_coop_payload(
        visual_peak={
            "action_starts": "00:11.0",
            "peak_timestamp": "00:27.0",
            "description": "Truck upside down mid-air",
        },
        sfx_events=[{"relative_sec": 14.2, "category": "impact", "cue": "thud"}],
    )
    res_good = editor.validate_decision(good, mode="coop_hindi", game="A Way Out")
    assert res_good["decision"] == "APPROVE"
    assert res_good["visual_peak"]["peak_relative_sec"] == 14.0
