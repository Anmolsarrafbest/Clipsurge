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
