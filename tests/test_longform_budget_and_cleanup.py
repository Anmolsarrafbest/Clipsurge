from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from GameplayAutomation.tools import episode_splitter as es, storage_cleanup as sc

IST = timezone(timedelta(hours=5, minutes=30))


def _make_sized_file(path: Path, size_bytes: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        if size_bytes > 0:
            f.seek(size_bytes - 1)
            f.write(b"\0")
    return path


def test_preflight_estimator_24mbps_default_and_cutoff(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_PLAN_SPEED_MBPS", "30.0")
    monkeypatch.setenv("UPLOAD_EFFECTIVE_EFFICIENCY", "0.80")
    monkeypatch.setenv("UPLOAD_SAFETY_BUFFER_SECONDS", "120")
    monkeypatch.setenv("UPLOAD_WINDOW_CUTOFF_IST", "20:10")

    # 2.5 GB at 24 Mbps (3 MB/s) ~= 833s + 120s buffer ~= 953s (~15.9 min)
    big = _make_sized_file(tmp_path / "big.mp4", 2_500_000_000)
    cutoff = es.cutoff_datetime_ist(datetime(2026, 12, 29, 18, 25, tzinfo=IST))
    assert (cutoff.hour, cutoff.minute) == (20, 10)

    fits_early, est_s, eff_mbps = es.can_finish_before_cutoff(
        big, datetime(2026, 12, 29, 18, 25, tzinfo=IST), cutoff,
    )
    assert fits_early is True
    assert eff_mbps == 24.0
    assert 940 <= est_s <= 970

    # At 20:00 IST (only 600s left), 953s upload MUST defer.
    fits_late, _, _ = es.can_finish_before_cutoff(
        big, datetime(2026, 12, 29, 20, 0, tzinfo=IST), cutoff,
    )
    assert fits_late is False

    # Measured slower throughput (10 Mbps -> 9.5 Mbps effective) rejects what 24 Mbps would accept.
    fits_slow, _, slow_eff = es.can_finish_before_cutoff(
        big, datetime(2026, 12, 29, 19, 45, tzinfo=IST), cutoff, measured_mbps=10.0,
    )
    assert slow_eff == 9.5
    assert fits_slow is False


def test_schedule_continuity_three_uploads_plus_3_days(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "STATE", tmp_path)
    monkeypatch.setenv("LONGFORM_SCHEDULE_GAP_DAYS", "3")
    videos = {
        "latest": {
            "snippet": {"title": "Delta Force Warfare: Nonstop Squad Action (Hindi)"},
            "status": {"privacyStatus": "private", "publishAt": "2027-02-03T13:30:00Z"},
            "contentDetails": {"duration": "PT56M38S"},
        }
    }
    manifest = tmp_path / "batch_schedule.json"
    rows = []
    for i in range(3):
        p = tmp_path / f"ep{i+1}.mp4"
        p.write_bytes(b"video")
        rows.append({"episode": i + 1, "game": "Far Cry 5", "duration_min": 35,
                     "file": str(p), "title": f"Action {i+1} | Far Cry 5", "video_id": None})
    es.save(manifest, rows)
    state = {}
    yt = MagicMock()
    yt.upload_full_video.side_effect = ["vid1", "vid2", "vid3"]
    with patch.dict("sys.modules", {"youtube_upload": yt}), \
         patch.object(es, "verify"), patch.object(es, "_probe", return_value=(2100, 2)):
        for _ in range(3):
            assert es.upload_one(manifest, rows, {}, state, videos)

    assert [r["publish_at"] for r in es.load_json(manifest)] == [
        "2027-02-06T13:30:00Z",
        "2027-02-09T13:30:00Z",
        "2027-02-12T13:30:00Z",
    ]
    assert state["_meta"]["last_longform_publish_utc"] == "2027-02-12T13:30:00Z"


def test_multi_upload_defer_at_cutoff_and_quota_exceeded(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "STATE", tmp_path)
    monkeypatch.setenv("UPLOAD_WINDOW_CUTOFF_IST", "20:10")
    monkeypatch.setenv("UPLOAD_SAFETY_BUFFER_SECONDS", "120")
    manifest = tmp_path / "multi_schedule.json"
    p1 = tmp_path / "small1.mp4"
    p2 = tmp_path / "small2.mp4"
    p1.write_bytes(b"1")
    p2.write_bytes(b"2")
    rows = [
        {"episode": 1, "game": "Far Cry 5", "duration_min": 35, "file": str(p1), "title": "A | Far Cry 5", "video_id": None},
        {"episode": 2, "game": "Far Cry 5", "duration_min": 35, "file": str(p2), "title": "B | Far Cry 5", "video_id": None},
    ]
    es.save(manifest, rows)
    state = {}
    yt = MagicMock()
    yt.upload_full_video.side_effect = RuntimeError("HttpError 403 quotaExceeded")
    with patch.dict("sys.modules", {"youtube_upload": yt}), \
         patch.object(es, "verify"), patch.object(es, "_probe", return_value=(2100, 2)):
        try:
            es.upload_one(manifest, rows, {}, state, {})
        except RuntimeError as exc:
            assert es.is_quota_exceeded_error(exc)
    saved = es.load_json(manifest)
    # Must NOT stay stuck as uploading or lose schedule state.
    assert saved[0].get("uploading") is None
    assert saved[0].get("publish_at") is None
    assert saved[0].get("video_id") is None


def test_cleanup_scheduled_processed_with_and_without_processing_details():
    ok_with, r1 = sc.is_youtube_video_safe_to_clean({
        "id": "v1",
        "status": {"uploadStatus": "processed", "privacyStatus": "private", "publishAt": "2027-02-06T13:30:00Z"},
        "processingDetails": {"processingStatus": "succeeded"},
    }, allow_scheduled=True)
    assert ok_with is True and r1 == "scheduled"

    # Older/processed videos where YouTube omits processingDetails MUST still pass.
    ok_omit, r2 = sc.is_youtube_video_safe_to_clean({
        "id": "v2",
        "status": {"uploadStatus": "processed", "privacyStatus": "private", "publishAt": "2027-02-06T13:30:00Z"},
    }, allow_scheduled=True)
    assert ok_omit is True and r2 == "scheduled"

    # Still processing -> skip.
    bad_proc, _ = sc.is_youtube_video_safe_to_clean({
        "id": "v3",
        "status": {"uploadStatus": "uploaded", "privacyStatus": "private", "publishAt": "2027-02-06T13:30:00Z"},
    }, allow_scheduled=True)
    assert bad_proc is False


def test_cleanup_dry_run_logs_skip_reasons_and_deletes_zero(tmp_path, capsys):
    out = tmp_path / "exports"
    export_file = out / "Far-Cry-5" / "Long Videos" / "2026-12-28" / "ep1.mp4"
    export_file.parent.mkdir(parents=True)
    export_file.write_bytes(b"video-bytes")
    digest = hashlib.sha256(export_file.read_bytes()).hexdigest()
    state = {
        "k1": {
            "game": "Far Cry 5",
            "video_type": "long_form_highlight",
            "source_path": str(export_file),
            "full_youtube_id": "v_proc",
            "full_uploaded_at": "2026-12-20T10:00:00Z",
            "edit_digest": digest,
        }
    }
    api = MagicMock()
    api.videos.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "v_proc", "status": {"uploadStatus": "uploaded", "privacyStatus": "private"}}]
    }
    counts = sc.run_storage_cleanup(
        state, api, output_root=out, dry_run=True,
        now=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc),
    )
    captured = capsys.readouterr().out
    assert export_file.is_file()
    assert counts["exports"] == 0
    assert counts["skip"] >= 1
    assert "Skipped" in captured
    assert "YouTube status ineligible" in captured
