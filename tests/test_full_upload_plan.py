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
            def list(self, *, part, playlistId, videoId, maxResults):
                matches = [
                    entry for entry in parent.playlist_inserts
                    if entry["snippet"]["playlistId"] == playlistId
                    and entry["snippet"]["resourceId"]["videoId"] == videoId
                ]
                return _FakeReq({"items": matches[:maxResults]})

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
        youtube_upload.ensure_playlist_video(yt_existing, "FULL_123", "Recording", "private")
        youtube_upload.ensure_playlist_video(yt_existing, "FULL_123", "Recording", "private")
        self.assertEqual(len(yt_existing.playlist_inserts), 1)

        yt_new = _FakeYouTube([])
        self.assertEqual(youtube_upload.get_or_create_playlist(yt_new, "Recording"), "PL_CREATED")
        self.assertEqual(len(yt_new.created_playlists), 1)

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            reel = td / "gameplay-reel.mp4"
            reel.write_bytes(b"fake")
            (td / "source.json").write_text(json.dumps({"title": "Epic Clutch"}), encoding="utf-8")
            fake_yt = _FakeYouTube()
            with (mock.patch.object(youtube_upload, "_client", return_value=fake_yt),
                  mock.patch.object(youtube_upload.vertical_renderer,"probe"),
                  mock.patch.object(youtube_upload.content_modes,"validate"),
                  mock.patch.object(youtube_upload.publication_gate,"claim")):
                vid = youtube_upload.upload(reel, "World War Z", "public", full_video_id="FULL_123")
            self.assertEqual(vid, "VID_1")
            desc = fake_yt.inserted_videos[0]["snippet"]["description"]
            self.assertIn("https://www.youtube.com/watch?v=FULL_123", desc)

    def test_full_upload_audience_and_game_playlists(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "match.mp4"
            source.write_bytes(b"fake recording")
            client = _FakeYouTube()
            with (
                mock.patch.object(youtube_upload, "_client", return_value=client),
                mock.patch.object(youtube_upload, "set_full_thumbnail"),
                mock.patch.object(youtube_upload, "set_full_playlist") as playlist,
            ):
                youtube_upload.upload_full_video(source, "Delta Force", privacy="public")
                youtube_upload.upload_full_video(source, "genshin-impact", privacy="public")
            self.assertEqual(playlist.call_args_list, [
                mock.call("VID_1", "Delta Force", "public"),
                mock.call("VID_2", "Genshin Impact", "public"),
            ])
            for video in client.inserted_videos:
                self.assertEqual(video["status"], {"privacyStatus": "public", "selfDeclaredMadeForKids": False})
            self.assertEqual(youtube_upload.gameplay_playlist("World War Z", "Highlights"), "Highlights")
            self.assertIsNone(youtube_upload.gameplay_playlist("Delta Force", None))

    def test_final_second_events_are_not_discarded(self):
        choose = run_gameplay.game_presets.choose_window
        self.assertEqual(choose(100, [{"time": 99.5, "confidence": 1}], 80), (87.5, 12.5))
        self.assertIsNone(choose(100, [{"time": 100, "confidence": 1}], 80))

    def test_bad_export_metadata_does_not_block_other_uploads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / "input"
            inputs.mkdir()
            records = {}
            for name, metadata in (("bad", "{broken"), ("good", '{"title": "Bhai kya hua?", "start": 12}')):
                folder = root / name
                folder.mkdir()
                source, reel = folder / "original.mp4", folder / "reel.mp4"
                source.touch()
                reel.touch()
                (folder / "source.json").write_text(metadata, encoding="utf-8")
                records[str(source)] = {"reel": str(reel), "source_path": str(source),
                                        "short_profile":"path-b-v1", "status": "awaiting-upload", "game": name}
            (root / "config.json").write_text(json.dumps({
                "youtube_privacy": "private", "upload_full_video": True, "max_full_uploads_per_day": 2,
            }))
            (root / "processed.json").write_text(json.dumps(records))
            fake = _FakeYouTube()
            with (
                mock.patch.object(run_gameplay, "ROOT", root),
                mock.patch.object(youtube_upload, "ready", return_value=True),
                mock.patch.object(youtube_upload, "_client", return_value=fake),
                mock.patch.object(youtube_upload.vertical_renderer,"probe"),
                mock.patch.object(youtube_upload.content_modes,"validate"),
                mock.patch.object(youtube_upload.publication_gate,"claim"),
                mock.patch.object(youtube_upload, "set_full_thumbnail"),
                mock.patch.object(youtube_upload, "set_full_playlist"),
                mock.patch.object(youtube_upload, "link_full_video_in_short", return_value=True),
            ):
                for day in ("2026-12-13","2026-12-14"):
                    with mock.patch.object(run_gameplay.publication_gate,"today",return_value=day):
                        self.assertEqual(run_gameplay.run_nightly(inputs, root / "out", root, 0, True), 0)
            self.assertEqual(len(fake.inserted_videos), 2)
            titles = [video["snippet"]["title"] for video in fake.inserted_videos]
            self.assertNotIn("#",titles[0])
            self.assertNotIn("bad highlights", titles[0])
            self.assertEqual(titles[1], "Bhai kya hua?")

    def test_thumbnail_and_playlist_retry_without_reuploading_video(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / "input" / "Top 10"
            inputs.mkdir(parents=True)
            edit = root / "out" / "Example" / "Long Videos" / "clip.mp4"
            edit.parent.mkdir(parents=True)
            edit.touch()
            (edit.parent / "source.json").write_text('{"cuts":[{},{}]}')
            run_gameplay.save_state(root / run_gameplay.LEDGER_FILENAME, {"edit": dict(
                source_path=str(edit), game="Example", video_type="long_form_highlight",
                status="long_form_pending", fingerprint=run_gameplay.file_fingerprint(edit))})
            (root / "config.json").write_text(json.dumps({
                "youtube_privacy": "private", "upload_full_video": True,
            }))
            fake = _FakeYouTube()
            with (
                mock.patch.object(run_gameplay, "ROOT", root),
                mock.patch.object(youtube_upload, "ready", return_value=True),
                mock.patch.object(youtube_upload, "_client", return_value=fake),
                mock.patch.object(run_gameplay, "valid_edit", return_value=True),
                mock.patch.object(youtube_upload, "set_full_thumbnail", side_effect=[OSError(), None]) as thumbnail,
                mock.patch.object(youtube_upload, "set_full_playlist", side_effect=[TimeoutError(), None]) as playlist,
            ):
                args = (root / "input", root / "out", root, 0, True)
                run_gameplay.run_nightly(*args)
                records = root / run_gameplay.LEDGER_FILENAME
                record = next(value for key, value in run_gameplay.load_state(records).items() if key != "_meta")
                self.assertEqual(set(record["full_metadata_pending"]), {"thumbnail", "playlist"})
                run_gameplay.run_nightly(*args)
                run_gameplay.run_nightly(*args)
                record = next(value for key, value in run_gameplay.load_state(records).items() if key != "_meta")
                self.assertNotIn("full_metadata_pending", record)
            self.assertEqual(len(fake.inserted_videos), 1)
            self.assertEqual([call.args[0] for call in thumbnail.call_args_list], ["VID_1", "VID_1"])
            self.assertEqual([call.args[0] for call in playlist.call_args_list], ["VID_1", "VID_1"])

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

    def test_busy_window_beats_isolated_peak_and_explains_score(self):
        rules = run_gameplay.game_presets
        events = [{"time": 25, "confidence": 2}, {"time": 160, "confidence": 1.8}]
        activity = [0] * 480
        activity[290:420] = [0.8] * 130
        ranking = {}
        chosen = rules.choose_window(240, events, 65, lead=15, mode="motion-and-audio",
                                     activity=activity, details=ranking)
        self.assertEqual(chosen[0],145)
        self.assertAlmostEqual(chosen[1],15.8)
        self.assertEqual(ranking["peak_seconds"], 160)
        self.assertAlmostEqual(ranking["score"], sum(ranking["points"].values()))
        self.assertLessEqual(ranking["score"], 100)

    def test_repeated_banner_does_not_beat_an_active_finish(self):
        rules = run_gameplay.game_presets
        events = [{"time": t, "confidence": 1, "reason": "mission complete"}
                  for t in (75, 80, 90, 200)]
        activity = [0] * 460
        activity[280:310] = [1] * 30
        details = {}
        with mock.patch.object(rules, "world_war_z_results", return_value=events):
            result = rules.plan("unused", "world-war-z", 230, [], activity=activity, details=details)
        self.assertEqual(result[2], 188)
        self.assertEqual(details["event_count"], 1)

    def test_genshin_damage_size_and_completion_compete_deterministically(self):
        rules = run_gameplay.game_presets
        damage = [{"time": t, "observed": 2000, "verified": True} for t in (20, 30, 40)]
        damage.append({"time": 160, "observed": 400001, "verified": True})
        story = [{"time": 280, "confidence": 2, "verified": True}]
        with mock.patch.object(rules, "genshin_cues", return_value=(damage, story)):
            for previous in ("verified-damage", "quest-complete", None):
                picked = rules.plan("unused", "genshin-impact", 310, [], previous)
                self.assertEqual((picked[0], picked[2]), ("verified-damage", 148))
            damage[:] = damage[:1]
            self.assertEqual(rules.plan("unused", "genshin-impact", 310, [])[0], "quest-complete")

    def test_delta_context_and_opening_order(self):
        kills = [{"time": t, "confidence": .9} for t in range(0, 141, 10)]
        reels = run_gameplay.game_presets.delta_force_reels(kills, 160)
        self.assertGreaterEqual(len(reels), 1)
        cuts = reels[0]
        total = sum(c["end"] - c["start"] for c in cuts)
        self.assertLessEqual(total, run_gameplay.game_presets.DELTA_MAX_SECONDS)
        self.assertGreaterEqual(total, run_gameplay.game_presets.DELTA_MIN_SECONDS)
        self.assertEqual(cuts[0]["rank"], 1)
        self.assertEqual(cuts[0]["start"], 8.8)

    def test_sparse_action_survives_a_long_quiet_recording(self):
        values = np.zeros(7200)
        values[3500:3510] = 15
        with mock.patch.object(run_gameplay, "motion_scores", return_value=values) as scan:
            activity = []
            peaks = run_gameplay.general_candidates("unused", False, "Other", activity=activity)
            scan.assert_called_once()
        self.assertEqual(len(peaks), 1)
        self.assertEqual(len(activity), len(values))
        self.assertGreaterEqual(peaks[0]["time"], 1750)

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
                mock.patch.object(run_gameplay, "media_info", side_effect=[media,{"format":{"duration":"13"}}]),
                mock.patch.object(run_gameplay, "general_candidates", return_value=[{"time": 25, "confidence": 1.2}]),
                mock.patch.object(run_gameplay.game_presets, "render"),
            ):
                status, _ = run_gameplay.run_recording(root / "sample.mp4", "Other Game", root / "output")
            self.assertEqual(status, "highlight-needs-review")
            metadata = json.loads((root / "output" / "source.json").read_text(encoding="utf-8"))
            self.assertTrue(metadata["review_required"])
            self.assertEqual(metadata["selection_reason"], "Visual motion only")
            self.assertEqual(metadata["ranking"]["peak_seconds"], 25)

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
                    "short_profile":"path-b-v1", "status": "awaiting-upload",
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

    def test_uploader_passes_partial_upload_responses_to_google_client(self):
        with (
            mock.patch.object(youtube_upload.Credentials, "from_authorized_user_file"),
            mock.patch.object(youtube_upload, "build") as build_client,
        ):
            youtube_upload._client()
        transport = build_client.call_args.kwargs["http"].http
        self.assertNotIn(308, transport.redirect_codes)
        self.assertIn(307, transport.redirect_codes)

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
                state_file = root / run_gameplay.LEDGER_FILENAME
                first = run_gameplay.load_state(state_file)
                original_key = next(key for key in first if key != "_meta")
                first[original_key]["full_youtube_id"] = "FIRST_VIDEO"
                run_gameplay.save_state(state_file, first)
                source.write_bytes(b"replacement footage")
                self.assertEqual(run_gameplay.run_nightly(*args), 0)
                renamed = source.with_name("renamed.mp4")
                source.rename(renamed)
                self.assertEqual(run_gameplay.run_nightly(*args), 0)
            records = run_gameplay.load_state(state_file)
            records.pop("_meta")
            self.assertEqual(len(records), 2)
            self.assertEqual(records[original_key]["full_youtube_id"], "FIRST_VIDEO")
            replacement = next(item for key, item in records.items() if key != original_key)
            self.assertEqual(replacement["source_path"], str(renamed))
            self.assertEqual(report.call_count, 3)

    def test_raw_and_unverified_long_inputs_stay_local_across_days(self):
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
                mock.patch.object(youtube_upload, "set_full_thumbnail"),
                mock.patch.object(youtube_upload, "set_full_playlist"),
                mock.patch.object(youtube_upload, "upload", side_effect=fake_short),
                mock.patch.object(youtube_upload, "link_full_video_in_short", return_value=True) as link,
                mock.patch.object(run_gameplay.publication_gate, "today") as local_day,
            ):
                for day, count in zip(("12", "12", "13", "14"), (1, 1, 2, 2)):
                    local_day.return_value = f"2026-12-{day}"
                    rc = run_gameplay.run_nightly(td / "input", out, st, minimum_age=0, allow_upload=True)
                    self.assertEqual(rc, 0)
                    self.assertEqual(len(upload_order), count)

            self.assertEqual([x[0] for x in upload_order], ["short", "short"])
            self.assertEqual([full_id for _, full_id in short_calls], [None, None])
            link.assert_not_called()
            self.assertEqual(full_calls, [])
            csv_file = st / "upload-history.csv"
            csv_text = csv_file.read_text(encoding="utf-8-sig")
            self.assertIn("fully_uploaded", csv_text)
            self.assertNotIn("short_only (full_pending)", csv_text)
            # Raw local files must NOT be deleted
            self.assertTrue(v1.is_file())
            self.assertTrue(v2.is_file())
            self.assertTrue(top10.is_file())


class TestUploadLedger(unittest.TestCase):
    def test_imports_existing_json_once_and_preserves_resume_state(self):
        import sqlite3
        from contextlib import closing

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / run_gameplay.LEDGER_FILENAME
            legacy = root / "processed.json"
            original = {
                "_meta": {
                    "upload_attempts_by_pacific_date": {"2026-12-13": 2},
                    "excluded_fingerprints": ["excluded-hash"],
                    "processing_failures": {"another": {"attempts": 2}},
                },
                "recording": {
                    "source_path": "moved.mp4", "fingerprint": "hash",
                    "full_session": "https://example.invalid/session", "full_upload_attempt": "retry",
                },
                "short": {"recording_key": "recording", "youtube_id": "SHORT"},
            }
            legacy.write_text(json.dumps(original), encoding="utf-8")
            self.assertEqual(run_gameplay.load_state(database), original)
            self.assertEqual(json.loads(legacy.read_text(encoding="utf-8")), original)
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
                self.assertEqual(db.execute("""
                    SELECT parent.source_path, short.youtube_id FROM upload_records AS short
                    JOIN upload_records AS parent ON parent.record_key = short.recording_key
                """).fetchall(), [("moved.mp4", "SHORT")])
                self.assertEqual(db.execute("SELECT day, count FROM daily_upload_counts").fetchall(),
                                 [("2026-12-13", 2)])
            legacy.write_text("{}", encoding="utf-8")
            self.assertEqual(run_gameplay.load_state(database), original)

    def test_failed_transaction_preserves_records_and_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / run_gameplay.LEDGER_FILENAME
            original = {
                "_meta": {"shorts_by_date": {"2026-12-13": 1}},
                "old": {"status": "awaiting-upload"},
            }
            run_gameplay.save_state(database, original)
            with self.assertRaises(TypeError):
                run_gameplay.save_state(database, {
                    "new": {"youtube_id": "SHORT"},
                    "_meta": {"shorts_by_date": {"2026-12-13": 2}, "invalid": object()},
                })
            self.assertEqual(run_gameplay.load_state(database), original)


class TestNightlyRegressions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.input = self.root / "input"
        self.input.mkdir()
        self.state = self.root / run_gameplay.LEDGER_FILENAME
        self.config = self.root / "config.json"
        self.config.write_text('{"youtube_privacy": "private"}', encoding="utf-8")
        self.enterContext(mock.patch.object(run_gameplay, "ROOT", self.root))
        self.enterContext(mock.patch.object(youtube_upload, "ready", return_value=True))
        self.upload = self.enterContext(mock.patch.object(youtube_upload, "upload", return_value="SHORT"))
        reel = self.root / "clip.mp4"
        reel.write_bytes(b"clip")
        run_gameplay.save_state(self.state, {
            "clip": {"reel": str(reel), "short_profile":"path-b-v1", "status": "awaiting-upload", "video_type": "gameplay_recording"}
        })

    def run_nightly(self):
        return run_gameplay.run_nightly(self.input, self.root / "output", self.root, 0, True)

    def test_blocked_shorts_skip_checksum(self):
        cases = (
            ({"max_shorts_per_day": 1}, {"shorts_by_date": {run_gameplay.time.strftime("%Y-%m-%d"): 1}}),
            ({"daily_upload_attempt_limit": 0}, {}),
        )
        for config, meta in cases:
            with self.subTest(config=config), mock.patch.object(run_gameplay, "reel_digest") as digest:
                state = run_gameplay.load_state(self.state)
                state["_meta"] = meta
                run_gameplay.save_state(self.state, state)
                self.config.write_text(json.dumps({"youtube_privacy": "private", **config}))
                self.assertEqual(self.run_nightly(), 0)
                digest.assert_not_called()
                self.upload.assert_not_called()

    def test_ready_upload_precedes_scan_and_scan_is_bounded(self):
        self.config.write_text('{"youtube_privacy": "private", "max_recordings_per_run": 1}')
        for folder in ("Action", "Desktop"):
            path = self.input / folder
            path.mkdir()
            for name in ("one.mp4", "two.mp4"):
                (path / name).write_bytes(folder.encode() + name.encode())
        events = []
        self.upload.side_effect = lambda *args, **kwargs: events.append("upload") or "SHORT"

        def render(source, *args):
            events.append(source.parent.name)
            return "highlight-needs-review", None

        with mock.patch.object(run_gameplay, "run_recording", side_effect=render), \
             mock.patch.object(run_gameplay, "check_render_space"):
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(events, ["upload", "Action"])
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(events, ["upload", "Action", "Action"])

    def test_duplicate_queue_rows_upload_only_once(self):
        state = run_gameplay.load_state(self.state)
        state["another"] = dict(state["clip"])
        run_gameplay.save_state(self.state, state)
        self.assertEqual(self.run_nightly(), 0)
        self.upload.assert_called_once()
        self.assertEqual(run_gameplay.load_state(self.state)["another"]["status"], "already-uploaded")

    def test_channel_check_failure_stops_uploads(self):
        with mock.patch.object(run_gameplay, "read_channel_uploads", side_effect=TimeoutError):
            self.assertEqual(self.run_nightly(), 1)
            self.upload.assert_not_called()
            self.assertEqual(run_gameplay.load_state(self.state)["clip"]["status"], "awaiting-upload")

    def test_revoked_login_stops_queue_until_token_changes(self):
        state = run_gameplay.load_state(self.state)
        another = self.root / "another.mp4"
        another.write_bytes(b"another")
        state["another"] = dict(state["clip"], reel=str(another))
        run_gameplay.save_state(self.state, state)
        token = self.root / "token.json"
        token.write_bytes(b"old")
        with mock.patch.object(youtube_upload, "TOKEN", token):
            self.upload.side_effect = youtube_upload.RefreshError("invalid_grant")
            self.assertEqual(self.run_nightly(), 1)
            self.assertEqual(self.upload.call_count, 1)
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(self.upload.call_count, 1)
            token.write_bytes(b"new credentials")
            self.upload.side_effect = None
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(self.upload.call_count, 2)

    def test_rate_limit_blocks_following_runs(self):
        from httplib2 import Response

        response = Response({"status": "429", "retry-after": "1800"})
        self.upload.side_effect = youtube_upload.HttpError(response, b'{"error":{"message":"Rate limited"}}')
        self.assertEqual(self.run_nightly(), 1)
        hold = run_gameplay.load_state(self.state)["_meta"]["youtube_hold"]
        self.assertEqual(hold["reason"], "rate-limit")
        self.assertGreater(hold["until"] - run_gameplay.time.time(), 1790)
        self.assertEqual(self.run_nightly(), 0)
        self.assertEqual(self.upload.call_count, 1)

    def test_daily_quota_retries_after_pacific_reset(self):
        from httplib2 import Response

        response = Response({"status": "403"})
        error = b'{"error":{"message":"Quota exceeded","errors":[{"reason":"quotaExceeded"}]}}'
        self.upload.side_effect = youtube_upload.HttpError(response, error)
        self.assertEqual(self.run_nightly(), 1)
        state = run_gameplay.load_state(self.state)
        hold = state["_meta"]["youtube_hold"]
        self.assertEqual(hold["reason"], "daily-quota")
        zone = run_gameplay.ZoneInfo("America/Los_Angeles")
        retry = run_gameplay.datetime.fromtimestamp(hold["until"], zone)
        self.assertEqual((retry.hour, retry.minute), (0, 0))

        hold["until"] = 0
        run_gameplay.save_state(self.state, state)
        self.upload.side_effect = None
        self.assertEqual(self.run_nightly(), 0)
        result = run_gameplay.load_state(self.state)
        self.assertNotIn("youtube_hold", result["_meta"])
        self.assertEqual(result["clip"]["youtube_id"], "SHORT")

    def test_session_edit_arrives_after_five_shorts_and_one_link_fails(self):
        original = self.root / "game.mp4"
        original.write_bytes(b"original")
        self.config.write_text('{"youtube_privacy":"private", "upload_full_video":true}')
        rows = {"rec": {"source_path": str(original), "youtube_id": "S0", "version": [8, 1],
                        "status": "short_only (full_pending)"}}
        rows["rec"]["fingerprint"] = run_gameplay.file_fingerprint(original)
        edit = self.root / "output" / "Delta-Force" / "Long Videos" / "edit.mp4"
        edit.parent.mkdir(parents=True)
        edit.write_bytes(b"edited highlights")
        version = [8, original.stat().st_mtime_ns]
        fp = rows["rec"]["fingerprint"]
        self.config.write_text(json.dumps(dict(youtube_privacy="private",upload_edited_highlights=True,
            delta_weekly_highlights=True, delta_saved_footage=True)))
        rows["rec"].update(game="Delta Force",video_type="gameplay_recording",version=version,
            full_gameplay_export=dict(session_edit=True,version=version,path=str(edit),
                                      fingerprint=run_gameplay.file_fingerprint(edit)))
        self.enterContext(mock.patch.object(run_gameplay,"valid_edit",return_value=True))
        self.enterContext(mock.patch.object(run_gameplay.delta_footage,"confirmed_uploads",return_value={}))
        for i in range(1, 5):
            rows[f"child{i}"] = {**rows["rec"], "youtube_id": f"S{i}", "recording_key": "rec"}
        run_gameplay.save_state(self.state, dict(rows, _meta={"delta_footage":{fp:dict(
            version=version,source=str(original),week="2000-01-01",released=True,removed=True)}}))
        snapshots = []

        def upload_full(*args, **kwargs):
            kwargs["on_uploaded"]("GAME")
            snapshots.append(run_gameplay.load_state(self.state))
            return "GAME"

        with (
            mock.patch.object(youtube_upload, "upload_full_video", side_effect=upload_full) as full,
            mock.patch.object(youtube_upload, "set_full_thumbnail"),
            mock.patch.object(youtube_upload, "set_full_playlist"),
            mock.patch.object(youtube_upload, "link_full_video_in_short",
                              side_effect=[True, True, TimeoutError(), True, True, True]) as link,
        ):
            self.assertEqual(self.run_nightly(), 1)
            for key in rows:
                self.assertEqual(snapshots[0][key]["description_link"], "pending")
                self.assertEqual(snapshots[0][key]["full_youtube_id"], "GAME")
            self.assertEqual(run_gameplay.load_state(self.state)["child2"]["description_link"], "pending")
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(link.call_count, 6)
            link.assert_called_with("S2", "GAME")
            full.assert_called_once()
            self.assertEqual(full.call_args.args[0], edit)
            self.upload.assert_not_called()
            for key in rows:
                self.assertEqual(run_gameplay.load_state(self.state)[key]["linked_full_id"], "GAME")

    def test_repeated_empty_lookups_stop_without_failing_uploads(self):
        run_gameplay.save_state(self.state, {"old": dict(youtube_id="OLD", full_youtube_id="FULL")})
        with mock.patch.object(youtube_upload, "link_full_video_in_short", return_value=False) as link:
            for _ in range(4):
                self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(link.call_count, 3)
            self.assertEqual(run_gameplay.load_state(self.state)["old"]["description_link"], "unavailable")
            self.upload.assert_not_called()

    def test_missing_render_resumes_only_with_expected_digest(self):
        reel = self.root / "restored.mp4"
        run_gameplay.save_state(self.state, {"lost": dict(short_profile="path-b-v1",status="awaiting-upload",
            reel=str(reel), reel_fingerprint=run_gameplay.reel_digest(self.root / "clip.mp4"))})
        self.assertEqual(self.run_nightly(), 0)
        self.assertEqual(run_gameplay.load_state(self.state)["lost"]["status"], "missing-render")
        self.upload.assert_not_called()
        reel.write_bytes(b"clip")
        self.assertEqual(self.run_nightly(), 0)
        self.upload.assert_called_once()

    def test_recover_interrupted_legacy_links_and_skip_excluded(self):
        run_gameplay.save_state(self.state, {
            "rec": {"full_youtube_id": "GAME", "version": [1, 2]},
            "old": {"youtube_id": "S", "recording_key": "rec", "version": [1, 2]},
            "other": {"youtube_id": "XX", "recording_key": "rec", "version": [1, 3]},
            "excluded": {"youtube_id": "ZZ", "full_youtube_id": "GAME", "never_upload": True},
        })
        with mock.patch.object(youtube_upload, "link_full_video_in_short", side_effect=[False, True]) as link:
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(run_gameplay.load_state(self.state)["old"]["description_link"], "pending")
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(link.call_args_list, [mock.call("S", "GAME")] * 2)

    def test_link_recovery_respects_existing_description(self):
        client = mock.MagicMock()
        videos = client.__enter__.return_value.videos.return_value
        snippet = {"description": "My custom text", "title": "Title", "categoryId": "20"}
        videos.list.return_value.execute.return_value = {"items": [{"snippet": snippet}]}
        with mock.patch.object(youtube_upload, "_client", return_value=client):
            self.assertTrue(youtube_upload.link_full_video_in_short("SHORT", "FULL"))
            self.assertTrue(youtube_upload.link_full_video_in_short("SHORT", "FULL"))
            self.assertTrue(snippet["description"].endswith("My custom text"))
            snippet["description"] = "a" * 4990
            with self.assertRaises(youtube_upload.DescriptionTooLong):
                youtube_upload.link_full_video_in_short("SHORT", "FULL")
            self.assertEqual(snippet["description"], "a" * 4990)
            videos.update.assert_called_once()

    def test_processing_backoff_manual_review_and_replacement(self):
        from clipsurge.workload import MediaStalled

        run_gameplay.save_state(self.state, {})
        game = self.input / "Game"
        game.mkdir()
        for name in ("a.mp4", "b.mp4", "healthy.mp4"):
            (game / name).write_bytes(name.encode())
        attempts = []

        def process(path, *args):
            attempts.append(path.name)
            if path.read_bytes() not in (b"healthy.mp4", b"fixed"):
                raise MediaStalled("no frames")
            return "no-highlights", None

        with (
            mock.patch.object(run_gameplay, "run_recording", side_effect=process),
            mock.patch.object(run_gameplay, "check_render_space"),
            mock.patch.object(run_gameplay.time, "strftime") as day,
        ):
            day.return_value = "2026-12-13"
            self.assertEqual(self.run_nightly(), 1)
            self.assertEqual(attempts, ["a.mp4", "b.mp4"])
            day.return_value = "2026-12-14"
            self.assertEqual(self.run_nightly(), 1)
            self.assertEqual(attempts[-2:], ["healthy.mp4", "a.mp4"])
            self.assertEqual(self.run_nightly(), 1)
            self.assertEqual(attempts[-1], "b.mp4")
            day.return_value = "2026-12-16"
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(len(attempts), 5)
            day.return_value = "2026-12-17"
            self.assertEqual(self.run_nightly(), 1)
            failures = run_gameplay.load_state(self.state)["_meta"]["processing_failures"]
            self.assertTrue(all(f["attempts"] == 3 and not f["retry_date"] for f in failures.values()))
            self.assertIn("processing-needs-review", (self.root / "upload-history.csv").read_text("utf-8-sig"))
            day.return_value = "2026-12-28"
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(len(attempts), 7)
            (game / "a.mp4").write_bytes(b"fixed")
            self.assertEqual(self.run_nightly(), 0)
            self.assertEqual(attempts[-1], "a.mp4")
            self.assertEqual(len(run_gameplay.load_state(self.state)["_meta"]["processing_failures"]), 1)

    def test_low_disk_does_not_count_as_a_bad_recording(self):
        import errno

        run_gameplay.save_state(self.state, {})
        game = self.input / "Game"
        game.mkdir()
        (game / "a.mp4").write_bytes(b"gameplay")
        with mock.patch.object(run_gameplay, "check_render_space", side_effect=OSError(errno.ENOSPC, "disk full")):
            self.assertEqual(self.run_nightly(), 1)
            self.assertFalse(run_gameplay.load_state(self.state).get("_meta", {}).get("processing_failures"))

    def test_genshin_verifies_largest_late_hit_in_six_checks(self):
        presets = run_gameplay.game_presets
        timestamps = [10, 20, 40, 50, 70, 80, 100]
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        checks = []
        timestamp = None

        def sample(value):
            nonlocal timestamp
            timestamp = value
            if not float(value).is_integer():
                checks.append(value)
            return frame

        def numbers(rows, region, positions):
            base = int(timestamp)
            if base not in timestamps:
                return []
            damage = 90000 if base == timestamps[-1] else base * 100
            positions[damage] = [(20 if timestamp == base else 30, 20)]
            return [damage]

        with mock.patch.object(presets, "genshin_damage_numbers", side_effect=numbers):
            damage, _ = presets.scan_genshin_samples(
                sample, lambda _: ([], None), 110, [{"time": t} for t in timestamps]
            )
        self.assertEqual(len(checks), 6)
        self.assertTrue(next(row for row in damage if row["time"] == timestamps[-1])["verified"])


class TestMediaWatchdog(unittest.TestCase):
    def test_blocked_stream_releases_worker(self):
        from clipsurge import workload

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(workload, "LOCK_PATH", Path(folder) / "worker.lock"):
            command = [sys.executable, "-B", "-c", "import time; time.sleep(10)"]
            with self.assertRaisesRegex(workload.MediaStalled, "Motion scan"):
                with workload.media_worker():
                    with workload.watched_ffmpeg(command, "Motion scan", idle_seconds=0.4) as (child, advance):
                        child.stdout.read(1)
            self.assertIsNotNone(child.poll())
            with workload.media_worker(timeout=0):
                pass

    def test_ongoing_output_survives_longer_than_idle_timeout(self):
        from clipsurge import workload

        code = "import time\nfor i in range(8):\n print(i, flush=True)\n time.sleep(.15)"
        command = [sys.executable, "-B", "-c", code]
        with workload.watched_ffmpeg(command, "Decode", idle_seconds=0.9) as (child, advance):
            lines = []
            for line in child.stdout:
                advance()
                lines.append(int(line))
        self.assertEqual(lines, list(range(8)))
        self.assertEqual(child.returncode, 0)

    def test_real_ffmpeg_progress_and_nonzero_exit(self):
        from clipsurge import workload

        progress = []
        workload.encode_video(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                               "color=black:size=64x64:duration=1", "-f", "null", "-"],
                              on_time=progress.append)
        self.assertGreater(progress[-1], 0)
        with self.assertRaisesRegex(RuntimeError, "Video encoding failed"):
            workload.encode_video(["ffmpeg", "-v", "error", "-invalid_argument_for_test"])


class TestWatcherRegressions(unittest.TestCase):
    def test_pause_or_remove_during_metadata_lookup_prevents_job(self):
        from clipsurge import watcher

        for operation in ("pause", "remove"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                db = Path(directory) / "watch.json"
                item = {"id": "watch", "channel": "channel", "project": "project", "name": "Test",
                        "paused": False, "since": 0, "seen": [], "queued": 0, "last_check": None,
                        "last_video": None, "error": "", "min_min": 5, "max_h": 4}
                db.write_text(json.dumps({"items": [item], "log": []}))

                def lookup(_):
                    if operation == "pause":
                        watcher.pause("watch", True)
                    else:
                        watcher.remove("watch")
                    return {"dur": 600, "live": False, "shorts": False}

                with mock.patch.object(watcher, "DB", db), \
                     mock.patch.object(watcher, "feed", return_value=([("vid", "New video", 1)], "")), \
                     mock.patch.object(watcher, "_info", side_effect=lookup), \
                     mock.patch.object(watcher.jobs, "create") as create:
                    self.assertEqual(watcher.check_all(), 0)
                    create.assert_not_called()
                items = json.loads(db.read_text())["items"]
                if operation == "pause":
                    self.assertTrue(items[0]["paused"])
                    self.assertEqual(items[0]["seen"], [])
                else:
                    self.assertEqual(items, [])



if __name__ == "__main__":
    unittest.main()
