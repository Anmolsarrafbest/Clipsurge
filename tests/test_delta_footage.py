import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "GameplayAutomation"))
import run_gameplay as app
import delta_footage as df


def test_owner_public_processed_and_bytes():
    api = MagicMock()
    api.channels.return_value.list.return_value.execute.return_value = {"items": [{"id": "owner"}]}
    items = [dict(id=name, snippet={"channelId": channel}, fileDetails={"fileSize": size},
                  status={"privacyStatus": privacy, "uploadStatus": status})
             for name, channel, privacy, status, size in (
                 ("ok", "owner", "public", "processed", "123"),
                 ("private", "owner", "private", "processed", "123"),
                 ("pending", "owner", "public", "uploaded", "123"),
                 ("foreign", "other", "public", "processed", "123"),
                 ("unknown", "owner", "public", "processed", "0"))]
    api.videos.return_value.list.return_value.execute.return_value = {"items": items}
    assert df.confirmed_uploads(api, {r["id"] for r in items}) == {"ok": 123}


def test_two_stage_cleanup(tmp_path):
    recording = tmp_path / "in" / "Delta Force" / "session.mp4"
    recording.parent.mkdir(parents=True)
    recording.write_bytes(b"source")
    root = tmp_path / "exports" / "Delta-Force" / "Saved Footage"
    fp = app.file_fingerprint(recording)
    week = "2026-12-14"
    folder = root / week / fp.split(":")[1]
    folder.mkdir(parents=True)
    saved = folder / "fight.mp4"
    saved.write_bytes(b"fight")
    entry = dict(source=str(recording), fp=fp, week=week, version=df.stamp(recording),
                 clips=[dict(name=saved.name, sha256=df.digest(saved))])
    (folder / "fights.json").write_text(json.dumps(entry))
    archive = {fp: df.register(entry, root)}
    state = {"_meta": {"delta_footage": archive},
             "raw": dict(game="Delta Force", video_type="gameplay_recording", version=df.stamp(recording),
                         fingerprint=fp, source_path=str(recording), full_youtube_id="match",
                         full_upload_bytes=4)}
    def clean(confirmed, pending):
        df.cleanup(app, tmp_path / "in", root, state, tmp_path / "test.sqlite", confirmed, pending,
                   lambda k, r: False, lambda p, f: True)
    clean({"match": 4}, {fp})
    clean({"match": 6}, set())
    assert recording.exists() and saved.exists()
    saved.write_bytes(b"damaged")
    with pytest.raises(ValueError):
        clean({"match": 4}, set())
    assert recording.exists()
    saved.write_bytes(b"fight")
    clean({"match": 4}, set())
    assert not recording.exists() and saved.exists()
    batch = df.weekly_sources([], archive, root, "2026-12-21", week, set(), set(), set(), set())
    assert batch[1] == [recording]
    assert batch[2][recording]["clips"][0]["path"] == saved
    state["week"] = dict(game="Delta Force", delta_week=week, full_youtube_id="recap",
                         video_type="long_form_highlight", version=[500, 100], saved_sessions=[fp])
    clean({"recap": 500}, set())
    assert saved.exists()
    state["teaser"] = dict(recording_key="week", video_type="short", youtube_id="teaser")
    personal = folder / "other.mp4"
    personal.write_bytes(b"keep")
    clean({"recap": 500}, set())
    clean({"recap": 500}, set())
    assert not saved.exists() and personal.read_bytes() == b"keep"
    assert archive[fp]["released"] == "recap"


def _fake_probe(duration=600.0, width=1920, height=1080, audio=1):
    def info(path):
        streams = [{"codec_type": "video", "width": width, "height": height}]
        for _ in range(audio):
            streams.append({"codec_type": "audio"})
        return {"format": {"duration": str(duration)}, "streams": streams}
    return info


def _build_verified_fixture(tmp_path, *, duration=600.0, hits=None, lead_pad=7.0, tail_pad=5.0,
                            top_k=df.DEFAULT_TOP_K_ARCHIVE, top_lead_pad=df.DEFAULT_TOP_LEAD_PAD,
                            top_tail_pad=df.DEFAULT_TOP_TAIL_PAD):
    from unittest.mock import patch
    recording = tmp_path / "in" / "Delta Force" / "match.mp4"
    recording.parent.mkdir(parents=True, exist_ok=True)
    recording.write_bytes(b"raw-gameplay-video")
    root = tmp_path / "exports" / "Delta-Force" / "Saved Footage"
    fp = app.file_fingerprint(recording)
    week = "2026-12-14"
    hits = hits if hits is not None else [{"time": 100.0, "confidence": 0.85, "hits": 3}]

    def fake_encode(cmd, **kwargs):
        out = Path(cmd[-1])
        out.write_bytes(b"clip-bytes-" + out.name.encode("ascii"))

    def clip_info(path):
        path = Path(path)
        if path == recording:
            return _fake_probe(duration=duration)(path)
        # Parse start/end ms from fight-001-<start>-<end>.mp4
        parts = path.stem.split("-")
        clip_dur = (int(parts[3]) - int(parts[2])) / 1000.0
        return _fake_probe(duration=clip_dur)(path)

    with patch.object(df, "encode_video", side_effect=fake_encode), \
         patch.object(df, "check_render_space"):
        entry = df.save_fights(recording, fp, week, hits, root, clip_info,
                               lead_pad=lead_pad, tail_pad=tail_pad,
                               top_k=top_k, top_lead_pad=top_lead_pad, top_tail_pad=top_tail_pad)
    archive = {fp: df.register(entry, root)} if entry else {}
    state = {"_meta": {"delta_footage": archive}}
    return recording, root, fp, week, entry, state, clip_info


def test_save_fights_widens_padding_and_clamps(tmp_path):
    # 13 well-spaced fights: ranks 1-12 get natural context (+15/-10), rank 13 gets compact (+7/-5).
    hits = [{"time": 50.0 + i * 80.0, "confidence": 0.9 - i * 0.01, "hits": 3} for i in range(13)]
    hits[0] = {"time": 1.0, "confidence": 0.99, "hits": 3}  # clamps start to 0
    recording, root, fp, week, entry, state, clip_info = _build_verified_fixture(
        tmp_path, duration=1050.0, hits=hits, lead_pad=7.0, tail_pad=5.0,
        top_k=12, top_lead_pad=15.0, top_tail_pad=10.0,
    )
    assert entry["pad_before"] == 7.0
    assert entry["pad_after"] == 5.0
    assert entry["top_k_archive"] == 12
    assert entry["top_pad_before"] == 15.0
    assert entry["top_pad_after"] == 10.0
    by_cue = {round(c["fight"]["first_cue"], 1): c for c in entry["clips"]}
    by_rank = {c["fight"]["rank"]: c for c in entry["clips"]}
    # Early fight at t=1.0s (ranked inside top 12): start clamped to 0.0, end = 1.0 + 1.2 + 10.0 = 12.2
    assert by_cue[1.0]["fight"]["rank"] <= 12
    assert by_cue[1.0]["start"] == 0.0
    assert by_cue[1.0]["end"] == pytest.approx(12.2)
    # Full top-12 fight at t=130.0s: start = 130 - 2.0 - 15.0 = 113.0, end = 130 + 1.2 + 10.0 = 141.2 (28.2s)
    assert by_cue[130.0]["fight"]["rank"] <= 12
    assert by_cue[130.0]["start"] == pytest.approx(113.0)
    assert by_cue[130.0]["end"] == pytest.approx(141.2)
    # Rank 13 gets compact +7/-5 padding (15.2s total).
    rank13 = by_rank[13]
    assert (rank13["end"] - rank13["start"]) <= 16.0


def test_cleanup_after_scan_holds_on_safety_guards(tmp_path, monkeypatch):
    # Long session (25 min) with only 1 fight -> held by false-negative guard.
    recording, root, fp, week, entry, state, clip_info = _build_verified_fixture(
        tmp_path, duration=1500.0, hits=[{"time": 200.0, "confidence": 0.9, "hits": 3}]
    )
    monkeypatch.setattr(app, "media_info", clip_info)
    state_file = tmp_path / "state.sqlite"
    res = df.cleanup_after_scan(
        app, tmp_path / "in", root, state, state_file, set(), set(), set(),
        lambda p, f: True, detect_fn=lambda c: [{"time": 5.0, "confidence": 0.9, "hits": 3}],
        decode_fn=lambda p, a: True,
    )
    assert res["deleted"] == []
    assert recording.exists()
    assert "only 1 fight" in state["_meta"]["delta_footage"][fp]["verify_hold"]

    # Normal session (10 min) with 1 fight: test pending edit, decode failure, redetect failure, tamper.
    tmp2 = tmp_path / "case2"
    recording2, root2, fp2, week2, entry2, state2, clip_info2 = _build_verified_fixture(
        tmp2, duration=600.0, hits=[{"time": 200.0, "confidence": 0.9, "hits": 3}]
    )
    monkeypatch.setattr(app, "media_info", clip_info2)
    sf2 = tmp2 / "state.sqlite"

    # Needed by pending edit
    df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, {fp2}, set(), set(),
                          lambda p, f: True, detect_fn=lambda c: [{"time": 9.0}], decode_fn=lambda p, a: True)
    assert recording2.exists()

    # Needed is None (missing retention plan)
    df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, None, set(), set(),
                          lambda p, f: True, detect_fn=lambda c: [{"time": 9.0}], decode_fn=lambda p, a: True)
    assert recording2.exists()

    # Pass 2 decode fails
    df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, set(), set(), set(),
                          lambda p, f: True, detect_fn=lambda c: [{"time": 9.0}], decode_fn=lambda p, a: False)
    assert recording2.exists()
    assert "decode error" in state2["_meta"]["delta_footage"][fp2]["verify_hold"]

    # Pass 2 re-detect fails (no kill-feed inside saved clip)
    df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, set(), set(), set(),
                          lambda p, f: True, detect_fn=lambda c: [], decode_fn=lambda p, a: True)
    assert recording2.exists()
    assert "no confirmed kill-feed" in state2["_meta"]["delta_footage"][fp2]["verify_hold"]

    # Pass 1 SHA-256 tamper
    saved_clip = root2 / week2 / fp2.split(":")[1] / entry2["clips"][0]["name"]
    orig_bytes = saved_clip.read_bytes()
    saved_clip.write_bytes(b"corrupted")
    df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, set(), set(), set(),
                          lambda p, f: True, detect_fn=lambda c: [{"time": 9.0}], decode_fn=lambda p, a: True)
    assert recording2.exists()
    assert "pass1 archive check failed" in state2["_meta"]["delta_footage"][fp2]["verify_hold"]
    saved_clip.write_bytes(orig_bytes)

    # Nightly verification never deletes before publication.
    df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, set(), set(), set(),
                          lambda p, f: True, detect_fn=lambda c: [{"time": 9.0}],
                          decode_fn=lambda p, a: True, verify_only=True)
    record = state2["_meta"]["delta_footage"][fp2]
    assert recording2.exists() and record["verified_manifest"] == record["manifest_hash"]
    assert "verify_hold" not in record
    # The explicit standalone cleanup path still supports previously archived sessions.
    res = df.cleanup_after_scan(app, tmp2 / "in", root2, state2, sf2, set(), set(), set(),
                                lambda p, f: True, detect_fn=lambda c: [{"time": 9.0}], decode_fn=lambda p, a: True)
    assert res["deleted"] == [str(recording2)]
    assert not recording2.exists()
    assert saved_clip.exists()
    assert state2["_meta"]["delta_footage"][fp2]["removed"] == "scan-verified"
    assert "verify_hold" not in state2["_meta"]["delta_footage"][fp2]
    batch = df.weekly_sources([], state2["_meta"]["delta_footage"], root2, "2026-12-21", week2, set(), set(), set(), set())
    assert batch[1] == [recording2]
    assert batch[2][recording2]["clips"][0]["path"] == saved_clip


def test_archive_library_rewidens_narrow_existing_archive(tmp_path, monkeypatch):
    from unittest.mock import patch
    recording, root, fp, week, entry, state, clip_info = _build_verified_fixture(
        tmp_path, duration=600.0, hits=[{"time": 100.0, "confidence": 0.9, "hits": 3}],
        lead_pad=1.0, tail_pad=1.0, top_k=0,
    )
    assert entry["pad_before"] == 1.0
    monkeypatch.setattr(app, "media_info", clip_info)
    monkeypatch.setattr(app, "delta_week", lambda p: week)
    cached = {}

    def fake_encode(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"widened-clip")

    with patch.object(df, "encode_video", side_effect=fake_encode), \
         patch.object(df, "check_render_space"):
        df.archive_library(
            app, tmp_path / "in", root, state, tmp_path / "state.sqlite", 0, set(), set(), cached,
            lead_pad=7.0, tail_pad=5.0, top_k=12, top_lead_pad=15.0, top_tail_pad=10.0,
        )
    refreshed = df.open_archive(root, state["_meta"]["delta_footage"][fp], verify=True)
    assert refreshed["pad_before"] == 7.0
    assert refreshed["pad_after"] == 5.0
    assert refreshed["top_k_archive"] == 12
    assert refreshed["clips"][0]["start"] == pytest.approx(83.0)
    assert refreshed["clips"][0]["end"] == pytest.approx(111.2)
