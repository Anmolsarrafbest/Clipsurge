from datetime import date, timedelta
import json
from unittest.mock import MagicMock

from GameplayAutomation.tools import away_out_queue as queue
from GameplayAutomation.tools import short_titles


def test_title_keeps_tags_and_uses_roman_hindi():
    title = short_titles.format_title("Far Cry 5", "Bhai " * 30, "Dosti")
    assert len(title) <= 100 and title.endswith(" #FarCry5 #Dosti #Shorts")
    assert short_titles.public_title("01-Bhai-Kya-Hua.mp4", "Far Cry 5") == (
        "Bhai Kya Hua #FarCry5 #DesiMasti #Shorts")
    assert short_titles.public_title("reel.mp4", "Delta Force", {"title": "Long Shot"}) == (
        "Itni door se nishana kaise lagega? #DeltaForce #Nishana #Shorts")
    assert "44,117" not in short_titles.public_title(
        "reel.mp4", "Genshin Impact", {"title": "44,117 Damage in One Hit"})


def sandbox_queue(tmp_path, monkeypatch, rows):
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
    assert rows["04-Mouse.mp4"] == existing["04-Mouse.mp4"]
    assert rows["01-Bhai-Kya-Hua.mp4"]["date"] == tomorrow.isoformat()
    assert rows["02-Driving.mp4"]["date"] == (tomorrow + timedelta(days=1)).isoformat()
    assert rows["05-Already.mp4"]["status"] == "uploaded"
    assert len(rows) == 4
    assert "#FarCry5" in (queue.QUEUE / "Shorts calendar.html").read_text()
    queue.archive("02-Driving.mp4", rows["02-Driving.mp4"])
    assert (folder / "02-Driving.mp4").is_file()


def test_upload_body_uses_saved_title_and_shared_cap(tmp_path, monkeypatch):
    rows = {}
    for i, game in enumerate((queue.AWO, queue.FAR_CRY, queue.FAR_CRY)):
        rows[f"{i:02}-Final.mp4"] = dict(game=game, status="queued", date=date.today().isoformat(),
                                         title=short_titles.format_title(game, f"Bhai kya hua {i}?", "Dosti"))
    sandbox_queue(tmp_path, monkeypatch, rows)
    api = queue.youtube_upload._client.return_value.__enter__.return_value
    monkeypatch.setattr(queue.youtube_upload, "MediaFileUpload", MagicMock())
    monkeypatch.setattr(queue.youtube_upload, "send_video", MagicMock(side_effect=["first", "second"]))
    queue.run()
    queue.run()
    calls = api.videos.return_value.insert.call_args_list
    assert [call.kwargs["body"]["snippet"]["title"] for call in calls] == [
        row["title"] for row in list(rows.values())[:2]]
    assert "#FarCry5" in calls[1].kwargs["body"]["snippet"]["description"]
    assert json.loads(queue.STATE.read_text())["02-Final.mp4"]["status"] == "queued"
