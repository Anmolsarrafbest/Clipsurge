import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
GA = ROOT / "GameplayAutomation"
sys.path.insert(0, str(GA))

import run_gameplay
import youtube_upload


class _FakeReq:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result

    def next_chunk(self, num_retries=3):
        return None, self._result


class _FakeYouTube:
    def __init__(self, existing_playlists=None):
        self.existing_playlists = existing_playlists or []
        self.inserted_videos = []
        self.playlist_inserts = []
        self.created_playlists = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def playlists(self):
        parent = self

        class _PL:
            def list(self, **kw):
                return _FakeReq({"items": parent.existing_playlists})

            def insert(self, part=None, body=None):
                parent.created_playlists.append(body)
                return _FakeReq({"id": "PL_CREATED"})

        return _PL()

    def playlistItems(self):
        parent = self

        class _PI:
            def insert(self, part=None, body=None):
                parent.playlist_inserts.append(body)
                return _FakeReq({"id": "PI_1"})

        return _PI()

    def videos(self):
        parent = self

        class _V:
            def insert(self, part=None, body=None, media_body=None):
                parent.inserted_videos.append(body)
                return _FakeReq({"id": f"VID_{len(parent.inserted_videos)}"})

        return _V()


class TestFullUploadPlan(unittest.TestCase):
    def test_build_thumbnail_creates_1280x720_jpeg_under_2mb(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            vid = td / "sample.mp4"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=6:size=640x360:rate=10", str(vid)],
                check=True,
            )
            thumb = youtube_upload.build_thumbnail(vid, "World War Z", td / "thumb.jpg", title="New York Episode 2", timestamp=2.0)
            self.assertTrue(thumb.is_file())
            self.assertLess(thumb.stat().st_size, 2 * 1024 * 1024)
            img = cv2.imread(str(thumb))
            self.assertEqual(img.shape[:2], (720, 1280))

    def test_playlist_lookup_and_short_description_link(self):
        yt_existing = _FakeYouTube([{"id": "PL_REC", "snippet": {"title": "Recording"}}])
        self.assertEqual(youtube_upload.get_or_create_playlist(yt_existing, "Recording"), "PL_REC")
        self.assertEqual(yt_existing.created_playlists, [])

        yt_new = _FakeYouTube([])
        self.assertEqual(youtube_upload.get_or_create_playlist(yt_new, "Recording"), "PL_CREATED")
        self.assertEqual(len(yt_new.created_playlists), 1)

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            reel = td / "gameplay-reel.mp4"
            reel.write_bytes(b"fake")
            (td / "source.json").write_text(json.dumps({"title": "Epic Clutch"}), encoding="utf-8")
            fake_yt = _FakeYouTube()
            with mock.patch.object(youtube_upload, "_client", return_value=fake_yt):
                vid = youtube_upload.upload(reel, "World War Z", "public", full_video_id="FULL_123")
            self.assertEqual(vid, "VID_1")
            desc = fake_yt.inserted_videos[0]["snippet"]["description"]
            self.assertIn("https://www.youtube.com/watch?v=FULL_123", desc)

    def test_game_events_outrank_motion_and_healing(self):
        rules = run_gameplay.game_presets
        action = [{"time": 25, "confidence": 2}]
        events = [
            {"time": 45, "confidence": .9, "kind": "elimination"},
            {"time": 55, "confidence": .9, "kind": "elimination"},
            {"time": 160, "confidence": .9, "kind": "victory"},
        ]
        with mock.patch.object(rules, "fortnite_eliminations", return_value=events):
            picked = rules.plan("unused", "fortnite", 180, action, "victory-royale")
            self.assertEqual(picked[0], "victory-royale")
            self.assertLessEqual(picked[2], 160)
            self.assertGreater(picked[2] + picked[3], 160)
        with mock.patch.object(rules, "fortnite_eliminations", return_value=events[:2]):
            self.assertEqual(rules.plan("unused", "fortnite", 180, action)[0], "elimination-streak")
        with mock.patch.object(rules, "world_war_z_results", return_value=events[2:]):
            self.assertEqual(rules.plan("unused", "world-war-z", 180, action)[0], "mission-result")
        distant = [dict(events[0], time=10), dict(events[1], time=70)]
        with mock.patch.object(rules, "fortnite_eliminations", return_value=distant):
            self.assertEqual(rules.plan("unused", "fortnite", 180, action)[0], "elimination-with-context")
        box = [[1, 1], [8, 1], [8, 8], [1, 8]]
        green = np.full((10, 10, 3), (0, 255, 0), dtype=np.uint8)
        pale = np.full((10, 10, 3), 230, dtype=np.uint8)
        self.assertEqual(rules.genshin_damage_numbers([(box, "43,250", .9)], green), [])
        self.assertEqual(rules.genshin_damage_numbers([(box, "43,250", .9)], pale), [43250])

    def test_delta_tracks_keep_stacked_rows_distinct(self):
        from auto_highlights import update_feed_tracks

        finished = []
        active = update_feed_tracks([], finished, 0, [(100, 25, .8), (100, 50, .7)])
        active = update_feed_tracks(active, finished, .25, [(100, 51, .8), (100, 26, .7)])
        self.assertEqual(sorted((row["y"], row["hits"]) for row in active), [(26, 2), (51, 2)])
        self.assertEqual(update_feed_tracks(active, finished, 1.5, []), [])
        self.assertEqual(len(finished), 2)

    def test_motion_only_highlight_is_rendered_for_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = {"format": {"duration": "65"}, "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080},
            ]}
            with (
                mock.patch.object(run_gameplay, "media_info", return_value=media),
                mock.patch.object(run_gameplay, "general_candidates", return_value=[{"time": 25, "confidence": 1.2}]),
                mock.patch.object(run_gameplay.game_presets, "render"),
            ):
                status, _ = run_gameplay.run_recording(root / "sample.mp4", "Other Game", root / "output")
            self.assertEqual(status, "highlight-needs-review")
            metadata = json.loads((root / "output" / "source.json").read_text(encoding="utf-8"))
            self.assertTrue(metadata["review_required"])
            self.assertEqual(metadata["selection_reason"], "Motion and audio only")

    def test_review_only_recording_holds_both_uploads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / "input"
            inputs.mkdir()
            source, reel = root / "source.mp4", root / "reel.mp4"
            source.touch()
            reel.touch()
            (root / "config.json").write_text(json.dumps({
                "youtube_privacy": "private", "upload_full_video": True,
            }))
            (root / "processed.json").write_text(json.dumps({
                str(source): {"source_path": str(source), "reel": str(reel), "status": "highlight-needs-review"},
            }))
            with (
                mock.patch.object(run_gameplay, "ROOT", root),
                mock.patch.object(youtube_upload, "ready", return_value=True),
                mock.patch.object(youtube_upload, "upload_full_video") as full,
                mock.patch.object(youtube_upload, "upload") as short,
            ):
                self.assertEqual(run_gameplay.run_nightly(inputs, root / "output", root, 0, True), 0)
            full.assert_not_called()
            short.assert_not_called()

    def test_scheduled_upload_safety_across_runs(self):
        for scenario in ("local-only", "renamed-exclusion", "dns", "timeout", "missing-token", "changed-reel"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                inputs = root / "input"
                sources = inputs / "Top 10"
                sources.mkdir(parents=True)
                source, reel = sources / "video.mp4", root / "reel.mp4"
                source.write_bytes(b"recording")
                reel.write_bytes(b"approved reel")
                state_file = root / "processed.json"
                config = {"youtube_privacy": "private", "upload_full_video": scenario == "local-only"}
                item = {
                    "source_path": str(source),
                    "status": "awaiting-upload",
                    "fingerprint": run_gameplay.file_fingerprint(source),
                    "version": [source.stat().st_size, source.stat().st_mtime_ns],
                    "reel": str(reel),
                    "reel_fingerprint": run_gameplay.file_fingerprint(reel),
                }
                if scenario == "renamed-exclusion":
                    renamed = source.with_name("renamed.mp4")
                    source.rename(renamed)
                    config["preview_only"] = [str(renamed)]
                if scenario == "changed-reel":
                    reel.write_bytes(b"different video")
                (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
                if scenario != "local-only":
                    state_file.write_text(json.dumps({str(source): item}), encoding="utf-8")
                failure = {"dns": [socket.gaierror(), "RECOVERED"],
                           "timeout": [TimeoutError()], "missing-token": []}.get(scenario)
                if failure is None:
                    failure = AssertionError("unexpected upload")
                with (
                    mock.patch.object(run_gameplay, "ROOT", root),
                    mock.patch.object(youtube_upload, "ready", return_value=scenario != "missing-token"),
                    mock.patch.object(youtube_upload, "upload", side_effect=failure) as short,
                    mock.patch.object(youtube_upload, "upload_full_video") as full,
                ):
                    args = (inputs, root / "out", root, 0)
                    first = run_gameplay.run_nightly(*args, allow_upload=scenario != "local-only")
                    second = run_gameplay.run_nightly(*args, allow_upload=True)
                self.assertEqual(short.call_count, {"dns": 2, "timeout": 1}.get(scenario, 0))
                full.assert_not_called()
                if scenario == "dns":
                    self.assertEqual((first, second), (1, 0))
                if scenario == "missing-token":
                    self.assertEqual((first, second), (1, 1))

    def test_resumable_session_is_saved_and_reused(self):
        request = mock.Mock(resumable_uri=None)

        def interrupted(**kwargs):
            request.resumable_uri = "https://example.invalid/session"
            raise TimeoutError()

        saved = mock.Mock()
        request.next_chunk.side_effect = interrupted
        with self.assertRaises(TimeoutError):
            youtube_upload.send_video(request, None, saved)
        saved.assert_called_once_with("https://example.invalid/session")

        resumed = mock.Mock()
        resumed.next_chunk.return_value = (None, {"id": "VIDEO"})
        self.assertEqual(youtube_upload.send_video(resumed, saved.call_args.args[0], saved), "VIDEO")
        self.assertEqual(resumed.resumable_uri, "https://example.invalid/session")
        self.assertTrue(resumed._in_error_state)

    def test_recording_versions_and_csv_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recordings = root / "input" / "Top 10"
            recordings.mkdir(parents=True)
            source = recordings / "match.mp4"
            source.write_bytes(b"first")
            (root / "config.json").write_text(json.dumps({"youtube_privacy": "private"}))
            with (
                mock.patch.object(run_gameplay, "ROOT", root),
                mock.patch.object(run_gameplay, "write_history_csv", side_effect=PermissionError("Excel has the report open")) as report,
            ):
                args = (root / "input", root / "exports", root, 0, False)
                self.assertEqual(run_gameplay.run_nightly(*args), 0)
                state_file = root / "processed.json"
                first = json.loads(state_file.read_text(encoding="utf-8"))
                original_key = next(key for key in first if key != "_meta")
                first[original_key]["full_youtube_id"] = "FIRST_VIDEO"
                state_file.write_text(json.dumps(first), encoding="utf-8")
                source.write_bytes(b"replacement footage")
                self.assertEqual(run_gameplay.run_nightly(*args), 0)
                renamed = source.with_name("renamed.mp4")
                source.rename(renamed)
                self.assertEqual(run_gameplay.run_nightly(*args), 0)
            records = json.loads(state_file.read_text(encoding="utf-8"))
            records.pop("_meta")
            self.assertEqual(len(records), 2)
            self.assertEqual(records[original_key]["full_youtube_id"], "FIRST_VIDEO")
            replacement = next(item for key, item in records.items() if key != original_key)
            self.assertEqual(replacement["source_path"], str(renamed))
            self.assertEqual(report.call_count, 3)

    def test_daily_cap_one_full_video_per_day_and_no_deletion(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            inp = td / "input" / "World War Z"
            inp.mkdir(parents=True)
            v1 = inp / "rec1.mp4"
            v2 = inp / "rec2.mp4"
            v1.write_bytes(b"111")
            v2.write_bytes(b"222")
            top10_dir = td / "input" / "Top 10" / "World War Z"
            top10_dir.mkdir(parents=True)
            top10 = top10_dir / "wwz_top10.mp4"
            top10.write_bytes(b"333")
            out = td / "exports"
            st = td / "state"
            st.mkdir()

            def fake_run_rec(source, game, target, prior=None):
                target.mkdir(parents=True, exist_ok=True)
                reel = target / "gameplay-reel.mp4"
                reel.write_bytes(b"reel")
                (target / "source.json").write_text(json.dumps({"title": source.stem, "start": 10.0}), encoding="utf-8")
                return "awaiting-upload", str(reel)

            upload_order = []
            full_calls = []
            short_calls = []

            def fake_full(source, game, **kw):
                full_calls.append((source.name, kw.get("playlist_name")))
                upload_order.append(("long", source.name))
                return f"FULL_{len(full_calls)}"

            def fake_short(reel, game, privacy, full_video_id=None, **kwargs):
                short_calls.append((Path(reel).parent.name, full_video_id))
                upload_order.append(("short", Path(reel).parent.name))
                return f"SHORT_{len(short_calls)}"

            (td / "config.json").write_text(json.dumps({
                "youtube_privacy": "public", "upload_full_video": True,
            }), encoding="utf-8")
            with (
                mock.patch.object(run_gameplay, "ROOT", td),
                mock.patch.object(run_gameplay, "run_recording", side_effect=fake_run_rec),
                mock.patch.object(youtube_upload, "ready", return_value=True),
                mock.patch.object(youtube_upload, "upload_full_video", side_effect=fake_full),
                mock.patch.object(youtube_upload, "upload", side_effect=fake_short),
                mock.patch.object(youtube_upload, "link_full_video_in_short", return_value=True),
                mock.patch.object(run_gameplay.time, "strftime") as local_day,
            ):
                for day, count in zip(("12", "12", "13", "14"), (2, 2, 4, 5)):
                    local_day.return_value = f"2026-12-{day}"
                    rc = run_gameplay.run_nightly(td / "input", out, st, minimum_age=0, allow_upload=True)
                    self.assertEqual(rc, 0)
                    self.assertEqual(len(upload_order), count)

            self.assertEqual([x[0] for x in upload_order], ["long", "short", "long", "short", "long"])
            self.assertEqual([full_id for _, full_id in short_calls], ["FULL_1", "FULL_2"])
            self.assertEqual(full_calls, [
                ("rec1.mp4", "Recording"),
                ("rec2.mp4", "Recording"),
                ("wwz_top10.mp4", "Highlights"),
            ])
            csv_file = st / "upload-history.csv"
            csv_text = csv_file.read_text(encoding="utf-8-sig")
            self.assertIn("long_form_uploaded", csv_text)
            self.assertIn("fully_uploaded", csv_text)
            self.assertNotIn("short_only (full_pending)", csv_text)
            # Raw local files must NOT be deleted
            self.assertTrue(v1.is_file())
            self.assertTrue(v2.is_file())
            self.assertTrue(top10.is_file())


if __name__ == "__main__":
    unittest.main()
