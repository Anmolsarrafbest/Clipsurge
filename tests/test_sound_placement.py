import json
from pathlib import Path
from unittest.mock import patch

import pytest

from GameplayAutomation.tools import (
    asset_library,
    audio_mix,
    content_modes,
    coop_render,
    head_shorts_editor as editor,
)


def test_ffmpeg_filter_generation_includes_adelay_and_amix():
    filters = []
    sfx_inputs = [
        (2, {"relative_sec": 4.25, "category": "impact", "cue": "vine_boom", "path": Path("vine_boom.wav")}),
        (3, {"relative_sec": 12.5, "category": "comedy", "cue": "tabla", "path": Path("indian_tabla_comedy.wav")}),
    ]
    audio_mix.finish(filters, content_modes.COOP, 1, 22.0, Path("bgm.mp3"), sfx_inputs=sfx_inputs)
    joined = ";".join(filters)
    assert "sidechaincompress" in joined
    assert "volume=-11dB,adelay=4250|4250" in joined
    assert "volume=-11dB,adelay=12500|12500" in joined
    assert "[main][duck][sfx0][sfx1]amix=inputs=4:duration=first:normalize=0," in joined


def test_snap_sfx_timestamp_all_categories():
    # impact: snaps to audio transient peak within ±1.2s
    assert audio_mix.snap_sfx_timestamp(
        {"relative_sec": 5.0, "category": "impact", "cue": "thud"},
        edited_duration=20.0,
        audio_envelope=[(3.0, 99.0), (4.6, 0.4), (5.42, 0.95), (6.5, 99.0)],
    ) == 5.42
    # impact fallback to frame_diffs when no audio envelope
    assert audio_mix.snap_sfx_timestamp(
        {"relative_sec": 5.0, "category": "impact", "cue": "thud"},
        edited_duration=20.0,
        frame_diffs=[(4.8, 12.0), (5.3, 44.0)],
    ) == 5.3
    # comedy: snaps to nearest word boundary
    assert audio_mix.snap_sfx_timestamp(
        {"relative_sec": 8.0, "category": "comedy", "cue": "bonk"},
        edited_duration=20.0,
        words=[(7.1, 7.6, "mic", "bhai"), (8.25, 8.8, "friend", "gaya")],
    ) == 8.25
    # ui: locks directly to matching silent_callout start
    assert audio_mix.snap_sfx_timestamp(
        {"relative_sec": 3.8, "category": "ui", "cue": "pop"},
        edited_duration=15.0,
        callouts=[{"relative_start_sec": 3.2, "text": "Pehla gaya"}],
    ) == 3.2
    # transitions: locks directly to cut_sec - 0.08
    assert audio_mix.snap_sfx_timestamp(
        {"relative_sec": 6.4, "category": "transitions", "cue": "whoosh"},
        edited_duration=15.0,
        cut_times=[6.0, 11.0],
    ) == 5.92


def test_prepare_sfx_enforces_spacing_and_cap_after_snapping():
    # Raw events are 2.0s apart (>= 1.8s), but snapping pulls first two to 1.2s apart -> second must be dropped.
    snapped = audio_mix.prepare_sfx_events(
        [
            {"relative_sec": 4.0, "category": "impact", "cue": "thud"},
            {"relative_sec": 6.0, "category": "impact", "cue": "vine_boom"},
            {"relative_sec": 12.0, "category": "comedy", "cue": "tabla"},
        ],
        mode=content_modes.COOP,
        seconds=20.0,
        audio_envelope=[(5.0, 0.9), (6.2, 0.9), (12.0, 0.8)],
    )
    assert [(e["relative_sec"], e["cue"]) for e in snapped] == [(5.0, "bass_thud"), (12.0, "tabla")]


def test_deterministic_fallback_when_llm_empty():
    # solo_silent with callout -> deterministic floor adds >=2 SFX (pop on callout + impact payoff)
    solo_fb = audio_mix.prepare_sfx_events(
        [], mode=content_modes.SOLO, seconds=14.0,
        callouts=[{"relative_start_sec": 3.4, "text": "Wipe"}], cut_times=[7.0],
    )
    assert len(solo_fb) >= 2
    assert solo_fb[0] == {"relative_sec": 3.4, "category": "ui", "cue": "bubble_pop"}
    assert any(e["category"] == "impact" for e in solo_fb)

    # coop_hindi with internal cut -> hook whoosh + cut whoosh + peak impact
    coop_fb = audio_mix.prepare_sfx_events(
        [], mode=content_modes.COOP, seconds=22.0, cut_times=[10.5],
        audio_envelope=[(1.0, 9.0), (15.4, 8.5)],
    )
    assert len(coop_fb) >= 3
    assert coop_fb[0] == {"relative_sec": 0.05, "category": "transitions", "cue": "whoosh"}
    assert any(e["relative_sec"] == 10.42 and e["cue"] == "whoosh" for e in coop_fb)
    assert any(e["relative_sec"] == 15.4 and e["category"] == "impact" for e in coop_fb)


def test_sfx_alias_resolution_and_disk_inventory():
    assert audio_mix.normalize_sfx_event({"time": 2.5, "sfx": "boom", "reason": "crash"}) == {
        "relative_sec": 2.5, "category": "impact", "cue": "vine_boom",
    }
    assert audio_mix.normalize_sfx_event({"time": 5.0, "sfx": "hit", "reason": "shot"}) == {
        "relative_sec": 5.0, "category": "impact", "cue": "bass_thud",
    }
    assert audio_mix.normalize_sfx_event({"time": 8.0, "sfx": "swoosh", "reason": "cut"}) == {
        "relative_sec": 8.0, "category": "transitions", "cue": "swoosh",
    }
    keys = editor.available_sfx_keys()
    assert "vine_boom" in keys and "bass_thud" in keys and "simple_whoosh" in keys
    resolved = audio_mix.resolve_sfx(
        audio_mix.prepare_sfx_events([], mode=content_modes.COOP, seconds=20.0),
        20.0, record_history=False,
    )
    assert len(resolved) >= 2
    assert all(Path(r["path"]).is_file() for r in resolved)


def test_ascii_sanitizer_strips_urdu_and_hook_is_opening_only(tmp_path):
    from GameplayAutomation.tools import hinglish_captions
    # Mixed Latin+Urdu token MUST transliterate (not drop!) before ASCII safety pass.
    cleaned = hinglish_captions.sanitize_ascii_roman("dیک liy aanko bhai")
    assert cleaned.isascii()
    assert "یک" not in cleaned
    assert cleaned == "dek liy aanko bhai"
    # Standalone Urdu Hindustani words stay intact in Roman script.
    assert hinglish_captions.sanitize_ascii_roman("یار بھائی دیکھو") == "yaar bhai dekho"
    ass = tmp_path / "words.ass"
    hinglish_captions.subtitles(ass, "4 enemies ne pakad liya!", [(0.5, 2.0, 0, "dیک liy aanko bhai")], 22.0)
    txt = ass.read_text(encoding="utf-8")
    assert txt.isascii()
    assert "0:00:00.00,0:00:03.50,Hook," in txt


def test_banned_generic_hook_rejected_and_cleaned_captions_kept():
    base = {
        "mode": "coop_hindi",
        "game": "Far Cry 5",
        "decision": "APPROVE",
        "scores": {"hook_0_to_2s": 7, "visual_clarity_muted": 7, "pacing_brevity": 8, "replay_or_comment_bait": 7, "overall_score": 7.25},
        "estimated_final_duration_sec": 22.0,
        "visual_peak": {"action_starts": "00:02.0", "peak_timestamp": "00:14.0", "description": "Truck crashes"},
        "segments": [{"start": "00:01.0", "end": "00:23.0", "purpose": "hook", "camera_mode": "wide_dynamic"}],
        "top_hook_text": "BHAI YEH KYA SCENE HAI",
        "silent_callouts": [],
        "sfx_events": [{"time": 0.1, "sfx": "whoosh"}, {"time": 13.0, "sfx": "boom"}],
        "cleaned_captions": [{"start": 1.0, "end": 3.0, "text": "dیک liy aanko bhai"}],
        "youtube_title": "Gaadi Thok Di Bhai",
        "youtube_description": "Pilot kaun tha?\n\n#FarCry5 #HindiGaming #Shorts",
        "hashtags": ["#FarCry5", "#HindiGaming", "#Shorts"],
    }
    bad = editor.validate_decision(base, mode="coop_hindi", game="Far Cry 5", source_duration=60.0)
    assert bad["decision"] == "REJECT"
    assert "Generic banned" in bad["reject_reason"]

    good = editor.validate_decision({**base, "top_hook_text": "4 enemies ne pakad liya!"}, mode="coop_hindi", game="Far Cry 5", source_duration=60.0)
    assert good["decision"] == "APPROVE"
    assert len(good["sfx_events"]) == 2
    assert good["sfx_events"][1]["cue"] == "vine_boom"
    assert good["cleaned_captions"][0]["text"].isascii()


def test_cue_matching_and_no_repeat_rotation(tmp_path):
    sounds = tmp_path / "sounds"
    hist = tmp_path / "asset_history.json"
    (sounds / "bgm" / "comedy").mkdir(parents=True)
    b1 = sounds / "bgm" / "comedy" / "track_a.mp3"
    b2 = sounds / "bgm" / "comedy" / "track_b.mp3"
    b1.write_bytes(b"a")
    b2.write_bytes(b"b")

    # Consecutive BGM picks never repeat even with identical seed.
    first_bgm = asset_library.pick_bgm(content_modes.COOP, seed="same", sounds_dir=sounds, history_path=hist)
    second_bgm = asset_library.pick_bgm(content_modes.COOP, seed="same", sounds_dir=sounds, history_path=hist)
    assert first_bgm != second_bgm
    assert json.loads(hist.read_text("utf-8"))["bgm:comedy"] == second_bgm.name

    # Cue-to-filename matching across real starter-pack names.
    (sounds / "sfx" / "comedy").mkdir(parents=True)
    for name in ("indian_tabla_comedy.wav", "indian_sitar_twang.wav", "indian_dhol_stinger.wav", "cartoon_bonk.wav"):
        (sounds / "sfx" / "comedy" / name).write_bytes(b"RIFF")

    assert asset_library.pick_sfx("comedy", "tabla", sounds_dir=sounds, history_path=hist).name == "indian_tabla_comedy.wav"
    assert asset_library.pick_sfx("comedy", "sitar", sounds_dir=sounds, history_path=hist).name == "indian_sitar_twang.wav"
    assert asset_library.pick_sfx("comedy", "dhol", sounds_dir=sounds, history_path=hist).name == "indian_dhol_stinger.wav"
    assert asset_library.pick_sfx("comedy", "bonk", sounds_dir=sounds, history_path=hist).name == "cartoon_bonk.wav"

    # Expanded cues accepted by head_shorts_editor validator.
    sfx, err = editor.validate_sfx_events([
        {"relative_sec": 2.0, "category": "impact", "cue": "vine_boom"},
        {"relative_sec": 8.0, "category": "comedy", "cue": "tabla"},
    ], 20.0)
    assert err is None and len(sfx) == 2


def test_coop_render_forwards_editorial_sfx_and_transitions(tmp_path):
    story = {
        "header": "ISKA SHORT BANA",
        "editorial": {
            "sfx_events": [{"relative_sec": 5.0, "category": "comedy", "cue": "tabla"}],
            "transition_events": [{"segment_boundary_index": 0, "style": "whip"}],
        },
    }
    fake_cuts = [{"start": 0.0, "end": 10.0}, {"start": 10.0, "end": 22.0}]
    with patch.object(coop_render, "plan", return_value=(fake_cuts, [])), \
         patch("GameplayAutomation.tools.split_layout.expand_cuts_by_layout", side_effect=lambda c: c), \
         patch.object(coop_render.vertical_renderer, "render", return_value=22.0) as mocked:
        coop_render.render(story, tmp_path / "out.mp4")
    kwargs = mocked.call_args.kwargs
    assert kwargs["sfx_events"] == story["editorial"]["sfx_events"]
    assert kwargs["transition_events"] == story["editorial"]["transition_events"]
    assert kwargs["editorial"] == story["editorial"]


def test_render_delta_force_respects_editorial_hook_and_callouts(tmp_path):
    from GameplayAutomation.tools import game_presets
    ed = {
        "top_hook_text": "Chopper 1 second mein gayab",
        "silent_callouts": [
            {"relative_start_sec": 3.2, "relative_end_sec": 4.5, "text": "Pehla gaya"},
            {"relative_start_sec": 7.8, "relative_end_sec": 9.2, "text": "Pura wipe"},
        ],
    }
    fake_probe = {"streams": [{"codec_type": "audio"}]}
    with patch("GameplayAutomation.tools.vertical_renderer.probe", return_value=fake_probe), \
         patch("GameplayAutomation.tools.vertical_renderer.render", return_value=12.0) as mocked:
        game_presets.render_delta_force(tmp_path / "df.mp4", tmp_path / "out.mp4", [{"start": 10.0, "end": 22.0}], editorial=ed)
    args, kwargs = mocked.call_args
    assert args[3] == "Chopper 1 second mein gayab"
    assert args[4] == [(3.2, 4.5, 1, "Pehla gaya"), (7.8, 9.2, 1, "Pura wipe")]
    assert kwargs["callouts"] == ed["silent_callouts"]
