import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from GameplayAutomation.tools import episode_splitter as es


def test_episode_ranges_merges_short_tail():
    # 110 min at 35-min target -> 35 + 35 + 35 + 5 (tail < 10 min merges into ep 3 -> 35, 35, 40)
    ranges = es.episode_ranges(110 * 60, target_minutes=35, min_tail_minutes=10)
    assert [(round((b - a) / 60, 1)) for a, b in ranges] == [35.0, 35.0, 40.0]

    # 118 min -> 35 + 35 + 35 + 13 (tail >= 10 min stays separate)
    ranges2 = es.episode_ranges(118 * 60, target_minutes=35, min_tail_minutes=10)
    assert [(round((b - a) / 60, 1)) for a, b in ranges2] == [35.0, 35.0, 35.0, 13.0]


def test_next_publish_slot_maintains_continuous_3_day_gap(tmp_path):
    sched = tmp_path / "episode_schedule.json"
    now = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
    s1 = es.next_publish_slot(sched, gap_days=3, now_utc=now)
    s2 = es.next_publish_slot(sched, gap_days=3, now_utc=now)
    s3 = es.next_publish_slot(sched, gap_days=3, now_utc=now)
    assert s1 == "2026-12-26T13:30:00Z"  # tomorrow 7:00 PM IST
    assert s2 == "2026-12-29T13:30:00Z"
    assert s3 == "2027-01-01T13:30:00Z"


def test_build_beep_filtergraph_zero_vs_multiple_beeps():
    g0 = es.build_beep_filtergraph(2, [], 1800.0)
    assert "amix=inputs=2:duration=first:normalize=0[mix]" in g0
    assert "sine=" not in g0

    g2 = es.build_beep_filtergraph(2, [(12.0, 12.5), (45.1, 45.8)], 1800.0)
    assert "between(t,12.000,12.500)+between(t,45.100,45.800)" in g2
    assert "sine=frequency=1000" in g2
    assert "volume=-14dB" in g2


def test_upload_wiring_passes_publish_at_and_skips_uploaded(tmp_path):
    src = tmp_path / "raw_session.mp4"
    src.write_bytes(b"video")
    out_dir = tmp_path / "eps"
    sched = tmp_path / "episode_schedule.json"
    fake_ep1 = out_dir / "Far-Cry-5-Ep-01.mp4"
    fake_ep1.parent.mkdir(parents=True)
    fake_ep1.write_bytes(b"ep1")
    fake_ep2 = out_dir / "Far-Cry-5-Ep-02.mp4"
    fake_ep2.write_bytes(b"ep2")

    manifest = out_dir / "raw_session_schedule.json"
    manifest.write_text(json.dumps([
        {"episode": 1, "title": "Far Cry 5 Gameplay Episode 1 (Hindi)", "file": str(fake_ep1),
         "duration_min": 35.0, "beeps": 0, "publish_at": "2026-12-26T13:30:00Z", "video_id": "ALREADY_UP"},
        {"episode": 2, "title": "Far Cry 5 Gameplay Episode 2 (Hindi)", "file": str(fake_ep2),
         "duration_min": 35.0, "beeps": 2, "publish_at": "2026-12-29T13:30:00Z", "video_id": None},
    ]), encoding="utf-8")

    fake_yt = MagicMock()
    fake_yt.ready.return_value = True
    fake_yt.upload_full_video.return_value = "NEW_VID_2"

    with patch.object(es, "_probe", return_value=(70 * 60, 2)), \
         patch.dict("sys.modules", {"youtube_upload": fake_yt}):
        result = es.run(
            src, game="Far Cry 5", start_ep=1, minutes=35, gap_days=3,
            out_dir=out_dir, no_beep=True, upload=True, schedule_file=sched,
        )

    assert len(result) == 2
    assert fake_yt.upload_full_video.call_count == 1
    kwargs = fake_yt.upload_full_video.call_args.kwargs
    assert kwargs["privacy"] == "private"
    assert kwargs["publish_at"] == "2026-12-29T13:30:00Z"
    assert kwargs["title"] == "Far Cry 5 Gameplay Episode 2 (Hindi)"
    saved = json.loads(manifest.read_text("utf-8"))
    assert [r["video_id"] for r in saved] == ["ALREADY_UP", "NEW_VID_2"]
