from datetime import datetime, timezone
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from GameplayAutomation.tools import episode_splitter as es
from episode_edit import valid_title


@pytest.mark.parametrize("minutes, count", [(40, 1), (60, 1), (72, 2), (76, 2), (110, 2), (145, 3), (260, 5)])
def test_ranges_use_real_breaks_and_cover_recording(minutes, count):
    def choose(path, mic, low, high, ideal):
        return min(high, ideal + 17)

    cuts = es.natural_ranges("source", minutes * 60, 1, choose=choose)
    assert len(cuts) == count
    assert cuts[0][0] == 0 and cuts[-1][1] == minutes * 60
    assert all(a[1] == b[0] for a, b in zip(cuts, cuts[1:]))
    assert all((35 if minutes in (72, 76) else 40) <= (b-a)/60 <= 60 for a,b in cuts)
    if count > 1:
        assert cuts[0][1] == minutes * 60 / count + 17


def test_no_arbitrary_cut_on_silent_mic():
    with patch.object(subprocess, "run", return_value=MagicMock(stderr="silence_start: 0 silence_end: 500")):
        with pytest.raises(ValueError, match="No safe"):
            es.natural_ranges("source", 4500, 1)


def test_gameplay_titles():
    assert not valid_title("Far Cry 5 Gameplay Episode 2 (Hindi)")
    assert not valid_title("Bach gaye! Part 1")
    assert valid_title("Truck seedha nadi mein! | Far Cry 5")


def test_incomplete_week_does_not_block_newer_week(tmp_path):
    groups = [("2026-12-14", [tmp_path/"one"]), ("2026-12-19", [tmp_path/"two"])]
    week, paths, saved = es.app.delta_footage.weekly_sources(
        groups, {}, tmp_path, "2026-12-26", "2026-12-07", {"2026-12-14"}, set(), set(), set())
    assert week == "2026-12-19" and paths == [tmp_path/"two"] and not saved


def test_nightly_preflight_cannot_upload_or_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "RECORDINGS", tmp_path)
    monkeypatch.setattr(es.app, "MIN_AGE_SECONDS", 0)
    src = tmp_path/"Game"/"match.mp4"
    src.parent.mkdir()
    src.write_bytes(b"example")
    config = dict(split_long_form=True, upload_edited_highlights=True, delete_verified_split_sources=True)
    with (patch.object(es.app, "read_channel_uploads", side_effect=AssertionError),
          patch.object(es, "_probe", return_value=(4300, 2)), patch.object(es, "require_space"),
          patch.object(es, "produce", side_effect=AssertionError),
          patch.object(es, "retire", side_effect=AssertionError)):
        assert es.nightly(config, {}, tmp_path/"output", plan_only=True) == 0
    assert src.is_file() and not (tmp_path/"output").exists()


def test_uncertain_upload_never_retries_blindly(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "STATE", tmp_path)
    path = tmp_path/"edit.mp4"
    path.write_bytes(b"example")
    manifest = tmp_path/"match_schedule.json"
    rows = [dict(file=str(path), episode=1, game="Game", title="Truck nadi mein gira!", duration_min=42)]
    yt = MagicMock()
    yt.upload_full_video.side_effect = ConnectionError("unknown outcome")
    with patch.dict("sys.modules", {"youtube_upload": yt}), patch.object(es, "verify"):
        with pytest.raises(ConnectionError):
            es.upload_one(manifest, rows, {}, {}, {})
        with patch.object(es.slots, "claim", side_effect=AssertionError):
            assert not es.upload_one(manifest, es.load_json(manifest), {}, {}, {})
    yt.upload_full_video.assert_called_once()


def test_reserved_dates_and_shared_upload_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "STATE", tmp_path)
    monkeypatch.setenv("LONGFORM_SCHEDULE_GAP_DAYS", "3")
    videos = {"one": dict(snippet={"title":"Other game"}, status={"publishAt":"2026-12-26T13:30:00Z"},
                          contentDetails={"duration":"PT45M"}),
              "short": dict(snippet={"title":"Far Cry 5"}, status={"publishAt":"2026-12-27T13:30:00Z"},
                            contentDetails={"duration":"PT30S"})}
    now = datetime(2026,12,25,17,tzinfo=timezone.utc)
    rows = [{"game":"Far Cry 5"}]
    when = es.next_release(videos, rows, now)
    assert when == "2026-12-29T13:30:00Z"
    assert not es.slots.claim(tmp_path, "weekly", videos, "2026-12-26T13:30:00Z")
    assert es.slots.claim(tmp_path, "weekly", videos, when)
    # Multiple uploads allowed on same evening IST day when each has a unique release date.
    assert es.next_release(videos, rows, now) == "2027-01-01T13:30:00Z"
    assert es.slots.claim(tmp_path, "story", videos, "2027-01-01T13:30:00Z")
    assert not es.slots.claim(tmp_path, "dup", videos, "2027-01-01T13:30:00Z")


def test_upload_skips_uploaded_and_limits_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "STATE", tmp_path)
    monkeypatch.setenv("LONGFORM_SCHEDULE_GAP_DAYS", "3")
    manifest = tmp_path / "session_schedule.json"
    rows = []
    for i in range(3):
        edit = tmp_path/f"{i}.mp4"
        edit.write_bytes(bytes([i]))
        rows.append(dict(episode=i+1, game="Far Cry 5", duration_min=37, file=str(edit),
                         title="Far Cry 5 Gameplay Episode 2 (Hindi)", video_id="already" if i == 0 else None))
    es.save(manifest, rows)
    yt = MagicMock()
    yt.upload_full_video.side_effect = ["uploaded-2", "uploaded-3"]
    with (patch.dict("sys.modules", {"youtube_upload":yt}), patch.object(es, "verify"),
          patch.object(es, "_probe", return_value=(2220,2)),
          patch.object(es, "event_title", side_effect=["Gaadi doob gayi | Far Cry 5","Pilot kaun hai? | Far Cry 5"])):
        assert es.upload_one(manifest, rows, {}, {}, {})
        assert es.upload_one(manifest, rows, {}, {}, {})
    assert yt.upload_full_video.call_count == 2
    kwargs = yt.upload_full_video.call_args_list[0].kwargs
    assert kwargs["privacy"] == "private" and kwargs["publish_at"].endswith("T13:30:00Z")
    assert kwargs["title"] == "Gaadi doob gayi | Far Cry 5"
    assert [r["video_id"] for r in es.load_json(manifest)] == ["already","uploaded-2","uploaded-3"]


def test_disk_wait_and_exclusions(tmp_path, monkeypatch):
    src = tmp_path/"Game"/"recording.mp4"
    src.parent.mkdir()
    src.write_bytes(b"test")
    fp = es.app.file_fingerprint(src)
    monkeypatch.setattr(es.app, "MIN_AGE_SECONDS", 0)
    assert not list(es.discover(tmp_path, {"shorts_only_sources":{"renamed.mp4":fp}}, {}))
    assert not list(es.discover(tmp_path, {"never_upload":[str(src)]}, {}))
    assert list(es.discover(tmp_path, {}, {})) == [(src, "Game", fp)]
    with (patch.object(es, "_probe", return_value=(4400,2)),
          patch.object(es.shutil, "disk_usage", return_value=MagicMock(free=290_000_000)),
          pytest.raises(OSError, match="Waiting for space")):
        es.produce(src, "Game", tmp_path/"out", {})
    assert src.exists() and not (tmp_path/"out").exists()


def test_retire_requires_complete_verified_split(tmp_path, monkeypatch):
    monkeypatch.setattr(es, "RECORDINGS", tmp_path/"input")
    monkeypatch.setattr(es, "EXPORTS", tmp_path/"exports")
    video = es.RECORDINGS/"Game"/"test.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"test source recording")
    manifest = tmp_path/"schedule.json"
    fp = es.app.file_fingerprint(video)
    rows = []
    for i in (1,2):
        dest = es.EXPORTS/"Game"/"Long Videos"/"day"/f"Game-{fp.split(':')[-1]}-{i:02d}.mp4"
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(bytes([i]))
        rows.append(dict(episode=i, title="Truck nadi mein kaise gira?", game="Game",
                         start=(i-1)*2200, end=i*2200, source_id=es.identity(video),
                         source=str(video), fp=fp, file=str(dest), scanned=True, sha256=es.app.reel_digest(dest)))
    config = {"delete_verified_split_sources":True}
    es.save(manifest, rows)
    with patch.object(es, "_probe", return_value=(4400,2)):
        assert not es.retire(video,manifest,{}, {}, {})
        dest.write_bytes(b"broken")
        with pytest.raises(ValueError):
            es.retire(video,manifest,config, {}, {})
        assert video.exists()
        dest.write_bytes(bytes([2]))
        rows[1]["start"] += 1
        es.save(manifest, rows)
        with pytest.raises(ValueError):
            es.retire(video,manifest,config, {}, {})
        assert video.exists()
        rows[1]["start"] -= 1
        es.save(manifest, rows)
        assert not es.retire(video,manifest,config, {}, {})
        assert video.exists()
        for r in rows:
            r["video_id"] = str(r["episode"])
        es.save(manifest, rows)
        videos = {i: {"id": i, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}
                  for i in ("1", "2")}
        assert not es.retire(video,manifest,config, {}, {"1": videos["1"]})
        monkeypatch.setattr(es, "STATE", tmp_path/"state")
        assert not es.retire(video, manifest, config, {}, videos)
        cs = es.candidate_state
        cs.checkpoint(cs.directory_for(es.STATE, video), dict(version=2, source_key=cs.source_key(video),
                                                              candidates=[], inventory_count=0))
        assert es.retire(video,manifest,config, {}, videos)
        assert not video.exists() and dest.exists()


def test_build_beep_filtergraph_zero_vs_multiple_beeps():
    g0 = es.build_beep_filtergraph(2, [], 1800.0)
    assert "amix=inputs=2:duration=first:normalize=0[mix]" in g0
    assert "sine=" not in g0

    g2 = es.build_beep_filtergraph(2, [(12.0, 12.5), (45.1, 45.8)], 1800.0)
    assert "between(t,12.000,12.500)+between(t,45.100,45.800)" in g2
    assert "sine=frequency=1000" in g2
    assert "volume=-14dB" in g2
