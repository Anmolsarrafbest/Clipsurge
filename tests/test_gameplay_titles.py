import json
from unittest.mock import MagicMock

import pytest

from GameplayAutomation.tools import channel_uploads, queued_videos, short_titles, youtube_upload


def montage():
    return {
        "game": "Delta Force", "mode": "kill-montage", "title": "Delta Force Eliminations",
        "full_title": "I Landed 9 Eliminations in 8 Seconds | Delta Force",
        "cuts": [
            dict(start=10, end=18, first_cue=11, last_cue=17, kill_cues=3),
            dict(start=21, end=26, first_cue=22, last_cue=25, kill_cues=4),
        ],
    }


def test_preview_matches_upload_and_uses_only_strongest_in_clip(tmp_path, monkeypatch):
    reel = tmp_path / "gameplay-reel.mp4"
    source = tmp_path / "source.json"
    original = json.dumps(montage())
    source.write_text(original, encoding="utf-8-sig")
    expected = "3 second mein kill feed pe 4 baar mera naam!"
    assert queued_videos.display_title(reel) == expected
    api = MagicMock()
    monkeypatch.setattr(youtube_upload, "_client", lambda: api)
    monkeypatch.setattr(youtube_upload, "MediaFileUpload", MagicMock())
    monkeypatch.setattr(youtube_upload, "send_video", MagicMock())
    monkeypatch.setattr(youtube_upload.publication_gate, "claim", MagicMock())
    monkeypatch.setattr(youtube_upload.vertical_renderer, "probe", MagicMock())
    monkeypatch.setattr(youtube_upload.content_modes, "validate", MagicMock())
    youtube_upload.upload(reel, "Delta Force", "private")
    sent = api.__enter__().videos().insert.call_args.kwargs["body"]["snippet"]
    assert sent["title"] == expected
    assert source.read_text(encoding="utf-8-sig") == original


@pytest.mark.parametrize("invalid", [
    None, {}, [None], [{"kill_cues": 4}], [dict(start=0, end=4, first_cue=1, last_cue=5, kill_cues=3)],
    [dict(start=0, end=4, first_cue=1, last_cue=1.5, kill_cues=4)],
    [dict(start=0, end=4, first_cue=1, last_cue=float("nan"), kill_cues=4)],
])
def test_invalid_evidence_does_not_borrow_recording_title(invalid):
    data = dict(montage(), cuts=invalid)
    assert short_titles.public_title("reel.mp4", "Delta Force", data) == "Is ladaai mein kiski chalegi?"


def test_rounds_up_and_never_combines_separate_fights():
    data = montage()
    data["cuts"][1].update(last_cue=25.25)
    assert short_titles.public_title("reel.mp4", "Delta Force", data).startswith("4 second mein kill feed pe 4")


def test_legacy_counts_do_not_invent_burst_times():
    data = dict(montage(), cuts=[dict(start=1, end=9, kill_cues=4), dict(start=11, end=17, kill_cues=2)])
    assert short_titles.public_title("reel.mp4", "Delta Force", data) == "Ek fight mein kill feed pe 4 baar mera naam!"
    for cut in data["cuts"]:
        cut["kill_cues"] = 1
    assert short_titles.public_title("reel.mp4", "Delta Force", data).startswith("2 fights,")


@pytest.mark.parametrize("fields", [
    {"title": "Bhai, ye kya tha?"},
    {"title": "Seedha nishana!", "manual_short": True},
    {"title": "Seedha nishana!", "editorial": {"youtube_title": "Seedha nishana!"}},
])
def test_authored_hooks_survive_metadata_reader(tmp_path, fields):
    reel = tmp_path / "gameplay-reel.mp4"
    (tmp_path / "source.json").write_text(json.dumps(dict(montage(), **fields)), encoding="utf-8")
    assert queued_videos.display_title(reel) == fields["title"]
    assert short_titles.public_title(reel, "Delta Force", youtube_upload.reel_metadata(reel)) == fields["title"]


def test_older_title_still_flags_possible_duplicate(tmp_path):
    reel = tmp_path / "gameplay-reel.mp4"
    reel.write_bytes(b"test")
    videos = {"old": {"snippet": {"title": "Is ladaai mein kiski chalegi?"}, "contentDetails": {"duration": "PT13S"}}}
    row = dict(reel=str(reel), game="Delta Force", status="awaiting-upload")
    probe = lambda _: dict(format={"duration": 13}, streams=[dict(codec_type="video", height=1920, width=1080)])
    assert channel_uploads.reconcile(videos, {"row": row}, lambda _: montage(), probe, lambda *_: False)
    assert row["status"] == "upload-needs-review"
    assert not row["short_channel_match"]["confirmed"]


@pytest.mark.parametrize("game,mode,signal,expected", [
    ("Genshin Impact", "spiral-abyss", {"stage": 12}, "Floor 12"),
    ("Genshin Impact", "imaginarium-theater", {"stage": 7}, "Act 7"),
    ("Genshin Impact", "verified-damage", {"verified_damage": 400001}, "400,001"),
    ("Fortnite", "victory-royale", {}, "Victory Royale"),
    ("World War Z", "mission-result", {}, "mission poora"),
])
def test_scoped_events(tmp_path, game, mode, signal, expected):
    reel = tmp_path / "gameplay-reel.mp4"
    data = dict(game=game, mode=mode, start=10, length=12, ranking=dict(peak_seconds=15, **signal))
    (tmp_path / "source.json").write_text(json.dumps(data), encoding="utf-8")
    title = short_titles.public_title(reel, game, youtube_upload.reel_metadata(reel))
    assert expected in title == queued_videos.display_title(reel)


@pytest.mark.parametrize("damage,peak", [(400000, 15), (44117, 12), (500000, 22)])
def test_no_low_or_out_of_frame_damage(damage, peak):
    data = dict(mode="verified-damage", start=10, length=12, ranking=dict(peak_seconds=peak, verified_damage=damage))
    assert str(damage) not in short_titles.public_title("reel.mp4", "Genshin Impact", data).replace(",", "")
