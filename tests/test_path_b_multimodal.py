import json
import sqlite3
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from GameplayAutomation.tools import (
    asset_library,
    audio_cleanup,
    audio_mix,
    content_modes,
    coop_candidates,
    head_shorts_editor as editor,
    hinglish_captions,
    publication_gate as gate,
    short_titles,
)
from clipsurge import env_config, llm, youtube


def _valid_coop(**overrides):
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
            "peak_timestamp": "00:14.5",
            "description": "Log-ramp truck launch flips upside down",
        },
        "segments": [
            {"start": "00:10.0", "end": "00:22.0", "purpose": "hook", "camera_mode": "single_player_focus"},
            {"start": "00:24.0", "end": "00:34.0", "purpose": "punchline", "camera_mode": "stacked_split"},
        ],
        "top_hook_text": "Dost ko chhod ke bhaag gaya",
        "silent_callouts": [],
        "sfx_events": [
            {"relative_sec": 4.0, "category": "impact", "cue": "thud"},
            {"relative_sec": 12.5, "category": "comedy", "cue": "funny"},
        ],
        "transition_events": [
            {"segment_boundary_index": 0, "style": "whip"},
        ],
        "youtube_title": "Bhai Stealth 2 Second Mein Khatam",
        "youtube_description": "Stealth bola tha aur poora jail jaag gaya.\n\nTumhare dost bhi aise hain?\n\n#AWayOut #HindiGaming #Shorts",
        "hashtags": ["#AWayOut", "#HindiGaming", "#Shorts"],
    }
    data.update(overrides)
    return data


def test_env_fallback_and_precedence_over_settings(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/\n"
        "LLM_API_KEY=dummy-test-key\n"
        "LLM_MODEL_RATING=gemini-3.5-flash-lite\n"
        "LLM_MODEL_VISION=gemini-3.5-flash-lite\n"
        "MAX_SHORTS_PER_DAY=2\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL_RATING", raising=False)
    monkeypatch.delenv("LLM_MODEL_VISION", raising=False)
    monkeypatch.setenv("MAX_SHORTS_PER_DAY", "3")  # OS env must NOT be overridden

    env_config._fallback_parse_env(env_file)
    assert env_config.max_shorts_per_day() == 3

    fake_settings = {
        "ai": {
            "providers": [{
                "id": "lmstudio", "name": "LM Studio", "base_url": "http://127.0.0.1:1234/v1",
                "api_key": "", "model": "local-small", "enabled": True,
            }],
            "roles": {"rating": "lmstudio", "search": "lmstudio"},
        }
    }
    with patch("clipsurge.settings.get", return_value=fake_settings):
        p = llm.provider("vision")
    assert p["from_env"] is True
    assert p["base_url"].startswith("https://generativelanguage.googleapis.com/")
    assert p["model"] == "gemini-3.5-flash-lite"


def test_remote_env_missing_key_fails_closed(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL_RATING", "gemini-3.5-flash-lite")
    monkeypatch.setenv("LLM_MODEL_VISION", "gemini-3.5-flash-lite")
    assert llm.model_id("vision") is None
    assert llm.chat_multimodal_json("sys", [{"type": "text", "text": "hi"}]) is None


def test_http_429_and_request_cap_return_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MAX_REQUESTS_PER_RUN", "1")
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL_FALLBACK_CHAIN", "gemini-3.5-flash-lite")
    monkeypatch.setenv("LLM_MODEL_VISION", "gemini-3.5-flash-lite")
    monkeypatch.setenv("LLM_OUTAGE_FALLBACK", "skip")
    llm.reset_request_budget()

    resp = MagicMock(status_code=429)
    with patch("clipsurge.llm.model_id", return_value="gemini-3.5-flash-lite"), \
         patch("clipsurge.llm.httpx.post", return_value=resp) as post:
        out = editor.evaluate_candidate(
            mode="coop_hindi", game="A Way Out",
            transcript_segments=[{"start": 1, "end": 3, "speaker": "mic", "text": "bhai"}],
            cache_dir=tmp_path, review_mode="api",
        )
    assert out["status"] == "rate_limited"
    assert out["decision"] is None
    assert post.call_count == 1  # never blindly retries HTTP 429

    # Second call hits LLM_MAX_REQUESTS_PER_RUN cap without issuing HTTP request.
    with patch("clipsurge.llm.model_id", return_value="gemini-3.5-flash-lite"), \
         patch("clipsurge.llm.httpx.post") as post2:
        out2 = editor.evaluate_candidate(
            mode="coop_hindi", game="A Way Out",
            transcript_segments=[{"start": 4, "end": 6, "speaker": "mic", "text": "scene"}],
            cache_dir=tmp_path, review_mode="api",
        )
    assert out2["status"] == "rate_limited"
    assert post2.call_count == 0
    llm.reset_request_budget()


def test_daily_cap_2_reserves_coop_and_priority_bypasses(tmp_path):
    (tmp_path / "away-out-queue.json").write_text(json.dumps({
        "coop1.mp4": {"date": gate.today(), "status": "queued"},
    }), encoding="utf-8")
    f_coop, f_df, f_extra, f_prio = [tmp_path / f"{n}.mp4" for n in ("coop", "df", "extra", "prio")]
    for f, b in zip((f_coop, f_df, f_extra, f_prio), (b"c", b"d", b"e", b"p")):
        f.write_bytes(b)

    # Under cap=2 with 1 queued co-op today: slot #2 is open for non-coop/Delta Force Warfare!
    assert gate.available("nightly", tmp_path, limit=2)
    assert gate.available("coop", tmp_path, limit=2)

    # Priority upload bypasses automated cap and does NOT consume slots.
    gate.claim(f_prio, "priority", tmp_path, limit=2)
    assert gate.available("nightly", tmp_path, limit=2)
    assert gate.available("coop", tmp_path, limit=2)
    # Same file digest cannot be claimed twice even as priority.
    with pytest.raises(gate.Held):
        gate.claim(f_prio, "priority", tmp_path, limit=2)

    # Nightly takes slot #2; co-op still retains its 1 reserved slot.
    gate.claim(f_df, "nightly", tmp_path, limit=2)
    assert not gate.available("nightly", tmp_path, limit=2)
    assert gate.available("coop", tmp_path, limit=2)

    # Co-op claims its 1 slot; second co-op/nightly are now blocked.
    gate.claim(f_coop, "coop", tmp_path, limit=2)
    assert not gate.available("coop", tmp_path, limit=2)
    with pytest.raises(gate.Held):
        gate.claim(f_extra, "nightly", tmp_path, limit=2)

    # Another priority upload STILL bypasses the full automated cap.
    f_prio2 = tmp_path / "prio2.mp4"
    f_prio2.write_bytes(b"p2")
    assert gate.available("priority", tmp_path, limit=2)
    gate.claim(f_prio2, "priority", tmp_path, limit=2)


def test_legacy_slot_schema_migrates_cleanly(tmp_path):
    db = tmp_path / "short-slots.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE slots(day TEXT PRIMARY KEY, digest TEXT UNIQUE, owner TEXT)")
        con.execute("INSERT INTO slots VALUES(?,?,?)", (gate.today(), "oldhash", "coop"))
    f2 = tmp_path / "df2.mp4"
    f2.write_bytes(b"new-delta")
    gate.claim(f2, "nightly", tmp_path, limit=2)
    with sqlite3.connect(db) as con:
        rows = con.execute("SELECT day, slot, owner FROM slots ORDER BY slot").fetchall()
    assert rows == [(gate.today(), 1, "coop"), (gate.today(), 2, "nightly")]


def test_group_speaker_turns():
    words = [
        (1.0, 1.3, "mic", "Bhai"),
        (1.4, 1.7, "mic", "dekh"),
        (2.4, 2.7, "mic", "ruk"),      # gap 0.7s > 0.45s -> new turn
        (2.8, 3.1, "friend", "Kya?"),  # speaker change -> new turn
    ]
    turns = coop_candidates.group_speaker_turns(words, max_gap=0.45)
    assert turns == [
        {"start": 1.0, "end": 1.7, "speaker": "mic", "text": "Bhai dekh"},
        {"start": 2.4, "end": 2.7, "speaker": "mic", "text": "ruk"},
        {"start": 2.8, "end": 3.1, "speaker": "friend", "text": "Kya?"},
    ]
    formatted = editor.format_turns_text(turns)
    assert "[00:01.0–00:01.7] mic: Bhai dekh" in formatted
    assert "[00:02.8–00:03.1] friend: Kya?" in formatted


def test_contact_sheet_multimodal_payload_and_cache_hash(tmp_path):
    # Generate a tiny 2-second test MP4 via FFmpeg.
    vid = tmp_path / "sample.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=10:d=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid)],
        check=True, timeout=30,
    )
    sheet = editor.build_contact_sheet(vid, 0.0, 2.0, cols=4, rows=3, out_path=tmp_path / "sheet.jpg")
    assert sheet.is_file() and sheet.stat().st_size > 1000

    payload = editor.build_multimodal_content("hello", sheet)
    assert isinstance(payload, list)
    assert payload[0]["type"] == "text"
    assert payload[1]["type"] == "image_url"
    assert payload[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")

    seen_calls = []

    def fake_llm(_sys, content):
        seen_calls.append(content)
        return _valid_coop()

    r1 = editor.evaluate_candidate(
        mode="coop_hindi", game="A Way Out",
        transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
        contact_sheet_path=sheet, cache_dir=tmp_path / "cache", review_mode="api", llm_call=fake_llm,
    )
    r2 = editor.evaluate_candidate(
        mode="coop_hindi", game="A Way Out",
        transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
        contact_sheet_path=sheet, cache_dir=tmp_path / "cache", review_mode="api", llm_call=fake_llm,
    )
    assert r1["status"] == "ok" and r1["cached"] is False and r1["multimodal"] is True
    assert r2["cached"] is True
    assert isinstance(seen_calls[0], list)
    assert len(seen_calls) == 1

    # Changing contact sheet bytes invalidates cache key.
    sheet.write_bytes(sheet.read_bytes() + b"\x00\x01")
    r3 = editor.evaluate_candidate(
        mode="coop_hindi", game="A Way Out",
        transcript_segments=[{"start": 10.0, "end": 12.0, "speaker": "mic", "text": "bhai"}],
        contact_sheet_path=sheet, cache_dir=tmp_path / "cache", review_mode="api", llm_call=fake_llm,
    )
    assert r3["cached"] is False
    assert len(seen_calls) == 2


def test_sfx_and_transition_events_validation():
    ok = editor.validate_decision(_valid_coop(), mode="coop_hindi", game="A Way Out")
    assert ok["decision"] == "APPROVE"
    assert len(ok["sfx_events"]) == 2
    assert ok["transition_events"] == [{"segment_boundary_index": 0, "style": "whip"}]

    too_many_sfx = _valid_coop(sfx_events=[
        {"relative_sec": 1.0, "category": "impact", "cue": "thud"},
        {"relative_sec": 5.0, "category": "ui", "cue": "pop"},
        {"relative_sec": 9.0, "category": "comedy", "cue": "funny"},
    ])
    assert editor.validate_decision(too_many_sfx, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"

    oob_sfx = _valid_coop(sfx_events=[{"relative_sec": 29.0, "category": "impact", "cue": "thud"}])
    assert editor.validate_decision(oob_sfx, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"

    bad_tr = _valid_coop(transition_events=[{"segment_boundary_index": 0, "style": "rainbow_beep"}])
    assert editor.validate_decision(bad_tr, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"

    oob_tr = _valid_coop(transition_events=[{"segment_boundary_index": 1, "style": "whip"}])
    assert editor.validate_decision(oob_tr, mode="coop_hindi", game="A Way Out")["decision"] == "REJECT"


def test_export_and_ingest_review_queue(tmp_path):
    qdir = tmp_path / "review_queue"
    out = editor.evaluate_candidate(
        mode="coop_hindi", game="A Way Out",
        transcript_segments=[{"start": 10.0, "end": 12.5, "speaker": "mic", "text": "bhaag bhai"}],
        clip_id="clip-61-test", review_dir=qdir, review_mode="export",
    )
    assert out["status"] == "exported"
    bundle = qdir / "clip-61-test"
    assert (bundle / "turns.txt").is_file()
    assert (bundle / "candidate.json").is_file()

    # Write a fake-approved payload whose recomputed average is < 6.8 (coop_hindi); ingest MUST reject it.
    bad = _valid_coop(scores={
        "hook_0_to_2s": 7, "visual_clarity_muted": 6, "pacing_brevity": 6, "replay_or_comment_bait": 6,
        "overall_score": 9.5,
    })
    (bundle / "editorial.json").write_text(json.dumps(bad), encoding="utf-8")
    summary = editor.ingest_review_queue(qdir)
    assert len(summary) == 1
    assert summary[0]["decision"] == "REJECT"
    assert summary[0]["overall_score"] == 6.25


def test_asset_library_discovery_empty_fallback_and_credits(tmp_path):
    sounds = tmp_path / "sounds"
    trans = tmp_path / "transitions"
    assert asset_library.pick_bgm(content_modes.COOP, sounds_dir=sounds) is None
    assert asset_library.pick_sfx("impact", "thud", sounds_dir=sounds) is None
    assert asset_library.pick_transition("whip", transitions_dir=trans) is None

    (sounds / "bgm" / "comedy").mkdir(parents=True)
    bgm = sounds / "bgm" / "comedy" / "quirky.wav"
    bgm.write_bytes(b"RIFF")
    (sounds / "bgm" / "credits.json").write_text(
        json.dumps({"comedy/quirky.wav": "Music: Quirky by Artist (CC BY 4.0)"}), encoding="utf-8"
    )
    (sounds / "sfx" / "impact").mkdir(parents=True)
    thud = sounds / "sfx" / "impact" / "big-thud.wav"
    thud.write_bytes(b"RIFF")

    picked_bgm = asset_library.pick_bgm(content_modes.COOP, sounds_dir=sounds)
    assert picked_bgm == bgm
    assert asset_library.bgm_credit(picked_bgm, sounds_dir=sounds) == "Music: Quirky by Artist (CC BY 4.0)"

    # Minimum 1.8s spacing and max 4 SFX enforced in audio_mix.resolve_sfx.
    resolved = audio_mix.resolve_sfx([
        {"relative_sec": 2.0, "category": "impact", "cue": "thud"},
        {"relative_sec": 3.5, "category": "impact", "cue": "thud"},  # too close (< 1.8s)
        {"relative_sec": 7.0, "category": "impact", "cue": "thud"},
        {"relative_sec": 12.0, "category": "impact", "cue": "thud"},
        {"relative_sec": 15.0, "category": "impact", "cue": "thud"},
        {"relative_sec": 18.0, "category": "impact", "cue": "thud"}, # exceeds max 4
    ], 20.0, sounds_dir=sounds)
    assert [r["relative_sec"] for r in resolved] == [2.0, 7.0, 12.0, 15.0]


def test_audio_cleanup_guards(tmp_path):
    assert audio_cleanup.cleanup_track1_clip(tmp_path / "x.mp4", 10.0, tmp_path / "o.wav", enabled=True)["status"] == "skipped"
    assert audio_cleanup.cleanup_track1_clip(tmp_path / "x.mp4", 40.0, tmp_path / "o.wav", enabled=True)["status"] == "skipped"
    with patch.object(audio_cleanup, "demucs_available", return_value=False):
        res = audio_cleanup.cleanup_track1_clip(tmp_path / "x.mp4", 24.0, tmp_path / "o.wav", enabled=True)
    assert res["status"] == "skipped"
    assert "demucs" in res["reason"].lower()


def test_remaining_bug_fixes_captions_youtube_and_short_titles():
    # 1. Single-word punchlines kept in hinglish_captions.chunks()
    assert hinglish_captions.chunks("Bhaag!") == ["Bhaag!"]
    assert hinglish_captions.chunks("Khatam") == ["Khatam"]
    assert hinglish_captions.chunks("   ") == []

    # 2. clipsurge/youtube.py infers DeltaForce even without explicit game name
    assert youtube.infer_game("Chopper wipe", "Warfare lobby clutch", []) == "DeltaForce"
    assert youtube.infer_game("Squad wipe", "Zero Dam loot run", []) == "DeltaForce"
    with pytest.raises(ValueError, match="Warfare only"):
        youtube.short_copy("Squad wipe", "Zero Dam loot run", [])

    # 3. short_titles.py loot regex parity + paragraph preservation + bgm_credit placement
    with pytest.raises(ValueError, match="Warfare only"):
        short_titles.format_title("Delta Force", "Crazy Loot Run")
    with pytest.raises(ValueError, match="Warfare only"):
        short_titles.short_description("", "Delta Force", {"description": "Fast looting"})

    desc = short_titles.short_description(
        "",
        "A Way Out",
        {"description": "Pehli line #viral\n\nDost ka reaction dekha?\n\n#OldTag"},
        bgm_credit="Music: Quirky by Artist (CC BY 4.0)",
    )
    assert desc == (
        "Pehli line\n\nDost ka reaction dekha?\n\n"
        "Music: Quirky by Artist (CC BY 4.0)\n\n"
        "#AWayOut #HindiGaming #Shorts"
    )
