from datetime import date, timedelta
import json
from unittest.mock import MagicMock

from GameplayAutomation.tools import away_out_queue as queue
from GameplayAutomation.tools import short_titles


def test_title_removes_tags_and_uses_roman_hindi():
    title = short_titles.format_title("Far Cry 5", "Bhai " * 30)
    assert len(title)<55 and "#" not in title
    assert short_titles.public_title("01-Bhai-Kya-Hua.mp4", "Far Cry 5") == (
        "Bhai Kya Hua")
    assert short_titles.public_title("reel.mp4", "Delta Force", {"title": "Long Shot"}) == (
        "Itni door se nishana kaise lagega?")
    assert "44,117" not in short_titles.public_title(
        "reel.mp4", "Genshin Impact", {"title": "44,117 Damage in One Hit"})


def sandbox_queue(tmp_path, monkeypatch, rows):
    monkeypatch.setattr(queue, "_local", {})
    monkeypatch.setattr(queue, "STATE", tmp_path / "queue.json")
    monkeypatch.setattr(queue, "QUEUE", tmp_path / "Queued Videos")
    monkeypatch.setattr(queue, "EXPORT", tmp_path / "A-Way-Out/Shorts/2026-12-20")
    monkeypatch.setattr(queue, "START", date.today())
    monkeypatch.setattr(queue.youtube_upload, "_client", MagicMock())
    monkeypatch.setattr(queue.channel_uploads, "fetch", lambda api: {})
    queue.STATE.write_text(json.dumps(rows))
    for name, row in rows.items():
        path = queue.queued_file(name, row)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"existing")


def test_interleaving_and_review_exclusions(tmp_path, monkeypatch):
    tomorrow = date.today() + timedelta(days=1)
    existing = {"04-Mouse.mp4": {"date": tomorrow.isoformat(), "status": "queued",
                                 "title": "Bhai kaunsa button? #AWayOut #BataoBhai #Shorts"}}
    sandbox_queue(tmp_path, monkeypatch, existing)
    folder = tmp_path / "Far-Cry-5/Shorts/2026-12-22"
    folder.mkdir(parents=True)
    for name in ("01-Bhai-Kya-Hua", "02-Driving", "03-Preview", "04-Wide", "05-Already", "raw"):
        (folder / (name + ".mp4")).write_bytes(name.encode())
    monkeypatch.setattr(queue, "probe", lambda path: {
        "streams": [{"codec_type": "video", "width": 1080, "height": 720 if "Wide" in path.name else 1920},
                    {"codec_type": "audio"}], "format": {"duration": "42"}})
    monkeypatch.setattr(queue.channel_uploads, "match", lambda videos, file, title, probe:
                        ("id", "file", True) if "Already" in file.name else None)
    rows = queue.prepare()
    assert rows == queue.prepare()
    assert rows["04-Mouse.mp4"]["status"] == "needs-review"
    assert len(rows)==1
    assert "0 queued" in (queue.QUEUE/"Shorts calendar.html").read_text()
    assert (folder/"02-Driving.mp4").is_file()


def test_upload_body_uses_saved_title_and_shared_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_SHORTS_PER_DAY", "1")
    rows = {}
    for i, game in enumerate((queue.AWO, queue.FAR_CRY, queue.FAR_CRY)):
        rows[f"{i:02}-Final.mp4"] = dict(game=game, status="queued", date=date.today().isoformat(),
                                         title=short_titles.format_title(game, f"Bhai kya hua {i}?"),
                                         scene_tag="DrivingFail", description="Raasta bhool gaye! #viral")
    sandbox_queue(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(queue,"approved",lambda *args: True)
    api = queue.youtube_upload._client.return_value.__enter__.return_value
    monkeypatch.setattr(queue.youtube_upload, "MediaFileUpload", MagicMock())
    monkeypatch.setattr(queue.youtube_upload, "send_video", MagicMock(side_effect=["first", "second"]))
    queue.run()
    queue.run()
    calls = api.videos.return_value.insert.call_args_list
    assert [call.kwargs["body"]["snippet"]["title"] for call in calls] == [
        row["title"] for row in list(rows.values())[:1]]
    assert calls[0].kwargs["body"]["snippet"]["description"] == "Raasta bhool gaye!\n\n#AWayOut #HindiGaming #Shorts"
    status_body = calls[0].kwargs["body"]["status"]
    assert status_body["privacyStatus"] == "private"
    assert status_body["publishAt"].endswith("Z")
    saved = json.loads(queue.STATE.read_text())
    assert saved["02-Final.mp4"]["status"] == "queued"
    assert saved["00-Final.mp4"]["publish_at"] == status_body["publishAt"]


def test_moved_morning_release_keeps_next_short_queued(monkeypatch):
    rows = {
        "01-previous.mp4": dict(status="uploaded", uploaded_on="2026-12-26",
                                publish_at="2026-12-28T04:25:28Z"),
        "02-next.mp4": dict(status="queued", date="2026-12-27"),
    }
    monkeypatch.setattr(queue, "prepare", lambda: rows)
    monkeypatch.setattr(queue.publication_gate, "today", lambda: "2026-12-27")
    claim = MagicMock(side_effect=AssertionError("Occupied morning"))
    monkeypatch.setattr(queue.publication_gate, "claim", claim)
    queue.run()
    claim.assert_not_called()
    assert rows["02-next.mp4"]["status"] == "queued"


def test_random_morning_publish_at_window():
    from datetime import datetime, timezone
    import random
    rng = random.Random(42)
    for _ in range(50):
        utc_iso, ist_label = queue.random_morning_publish_at("2026-12-25", rng=rng)
        assert utc_iso.endswith("Z")
        utc_dt = datetime.fromisoformat(utc_iso.replace("Z", "+00:00"))
        ist_dt = utc_dt.astimezone(queue.publication_gate.IST)
        assert ist_dt.date().isoformat() == "2026-12-26"
        assert (9, 0, 0) <= (ist_dt.hour, ist_dt.minute, ist_dt.second) <= (11, 0, 0)
        assert ist_label.startswith("2026-12-26 ")
        assert ist_label.endswith(" IST")


def test_main_and_app_copy_keep_links_and_drop_fluff():
    from clipsurge.youtube import short_copy
    link = "https://example.com/play#chapter"
    desc = short_titles.short_description("long-shot.mp4", "Delta Force",
                                          {"manual_description": link + " #viral #Shorts"})
    assert desc == link + "\n\n#DeltaForce #HindiGaming #Shorts"
    assert short_copy("Bhai ye kya hua? #FarCry5 #Shorts", link+" #viral #farcry5",
                      ["HindiGaming","Zipline"]) == ("Bhai ye kya hua?",link+"\n\n#FarCry5 #HindiGaming #Shorts")


def test_fill_evening_slot_prefers_different_game_then_same_game(tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_SHORTS_PER_DAY", "2")
    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    day2 = (date.today() + timedelta(days=2)).isoformat()
    rows = {
        "01-Today.mp4": dict(game=queue.AWO, status="uploaded", date=today, uploaded_on=today,
                             title="Already AWO", description="d", youtube_id="old1"),
        "02-SameGame.mp4": dict(game=queue.AWO, status="queued", date=tomorrow,
                                title="Same AWO", description="d"),
        "03-DiffGame.mp4": dict(game=queue.FAR_CRY, status="queued", date=day2,
                                title="Diff FC5", description="d"),
    }
    sandbox_queue(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(queue, "approved", lambda *args: True)
    assert queue.pick_fallback_candidate(rows, today) is None
    rows["02-SameGame.mp4"]["date"] = today
    rows["03-DiffGame.mp4"]["date"] = today
    # Different game wins among due items.
    assert queue.pick_fallback_candidate(rows, today).name == "03-DiffGame.mp4"

    # Once no different game remains, same game is allowed as fallback.
    rows.pop("03-DiffGame.mp4")
    assert queue.pick_fallback_candidate(rows, today).name == "02-SameGame.mp4"


def test_prepare_skips_legacy_uploaded_row_without_date(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "_local", {})
    monkeypatch.setattr(queue, "STATE", tmp_path / "queue.json")
    monkeypatch.setattr(queue, "QUEUE", tmp_path / "Queued Videos")
    monkeypatch.setattr(queue, "EXPORT", tmp_path / "A-Way-Out/Shorts/2026-12-20")
    monkeypatch.setattr(queue, "START", date.today())
    monkeypatch.setattr(queue.youtube_upload, "_client", MagicMock())
    monkeypatch.setattr(queue.channel_uploads, "fetch", lambda api: {})
    rows = {
        "01-Three-Two-One.mp4": {"status": "uploaded", "youtube_id": "legacy1"},
        "02-Kheench-Bhai.mp4": {"status": "uploaded", "youtube_id": "legacy2"},
    }
    queue.STATE.write_text(json.dumps(rows), encoding="utf-8")
    out = queue.prepare()
    assert out["01-Three-Two-One.mp4"]["status"] == "uploaded"
    assert out["02-Kheench-Bhai.mp4"]["status"] == "uploaded"


def test_parse_timecode_accepts_over_60_min_and_rejects_bad_ranges():
    import pytest
    from GameplayAutomation.tools import head_shorts_editor as editor
    assert editor.parse_timecode("66:37.2") == 3997.2
    assert editor.parse_timecode("096:31.9") == 5791.9
    assert editor.parse_timecode("1:05:10.5") == 3910.5
    with pytest.raises(ValueError):
        editor.parse_timecode("1:65:00")
    with pytest.raises(ValueError):
        editor.parse_timecode("10:70.0")


def test_nightly_script_sends_pending_before_rendering():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "GameplayAutomation" / "Run-Nightly.ps1").read_text(encoding="utf-8")
    i_shorts_run = script.index("& $python @arguments")
    i_coop = script.index("& $python -u $coopScript 2>&1")
    i_fill = script.index("--fill-evening-slot")
    i_pending = script.index("--auto-upload-pending")
    i_longform = script.index("--render-only --defer-cleanup")
    assert i_coop < i_pending < i_shorts_run < i_fill < i_longform < script.index("--cleanup-only")
