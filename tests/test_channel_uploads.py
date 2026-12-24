from unittest.mock import MagicMock
import pytest
from GameplayAutomation.tools import channel_uploads as uploads


def remote(title, vertical=True, size=100):
    return dict(snippet=dict(title=title, channelId="mine"), contentDetails=dict(duration="PT2M57S"),
                status=dict(uploadStatus="processed"), fileDetails=dict(fileSize=str(size),
                videoStreams=[dict(widthPixels=1080, heightPixels=1920 if vertical else 720)]))


def probe(path):
    return dict(format=dict(duration="176.7"), streams=[dict(codec_type="video", width=720, height=1280)])


def test_match_before_intro(tmp_path):
    path = tmp_path / "changed.mp4"
    path.write_bytes(b"edited")
    old = remote("other title")
    old["contentDetails"]["duration"] = "PT35S"
    assert not uploads.match({"old": old}, path, "changed", probe)
    assert uploads.match({"old": old}, path, "changed", probe,
                         original={"size": 100, "duration": 35})[2]


def test_pagination_and_partial_results():
    api = MagicMock()
    api.channels().list().execute.return_value = {"items": [
        dict(id="mine", contentDetails=dict(relatedPlaylists=dict(uploads="playlist")))]}
    pages = api.playlistItems().list().execute
    pages.side_effect = [dict(items=[dict(contentDetails=dict(videoId="a"))], nextPageToken="next"),
                         dict(items=[dict(contentDetails=dict(videoId="b"))])]
    videos = api.videos().list().execute
    videos.side_effect = [dict(items=[dict(id=key, **remote(key))]) for key in ("a", "b")]
    assert set(uploads.fetch(api)) == {"a", "b"}
    pages.side_effect = [dict(items=[dict(contentDetails=dict(videoId="missing"))])]
    videos.side_effect = [dict(items=[])]
    with pytest.raises(ValueError, match="Incomplete"):
        uploads.fetch(api)


def test_restored_scene_needs_vertical_counterpart(tmp_path):
    path = tmp_path / "01-Final-Fight.mp4"
    path.write_bytes(b"render")
    row = dict(reel=str(path), status="awaiting-upload", restored_from="source",
               full_youtube_id="source", not_before_date="2099-01-01")
    videos = {"source": remote("Final Fight (Full Scene) | Game", False)}
    args = (videos, {"key": row}, lambda p: {"title": "Retitled"}, probe, lambda *args: False)
    assert not uploads.reconcile(*args)
    videos["short"] = remote("Final Fight | Game Story")
    assert uploads.reconcile(*args)
    assert row["short_channel_match"]["id"] == "short"
    assert row["status"] == "already-uploaded" and "youtube_id" not in row
    assert not uploads.reconcile(*args)
    assert path.exists()


def test_renamed_upload_and_ambiguous_title(tmp_path):
    path = tmp_path / "reel.mp4"
    path.write_bytes(b"render")
    videos = {"a": remote("Old name", size=6)}
    assert uploads.match(videos, path, "New name", probe)[2]
    videos["a"] = remote("Old name")
    assert not uploads.match(videos, path, "Old name", probe)[2]
    videos["a"]["contentDetails"]["duration"] = "PT50S"
    assert uploads.match(videos, path, "Old name", probe) is None
