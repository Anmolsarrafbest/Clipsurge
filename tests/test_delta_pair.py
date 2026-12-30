import json
from datetime import datetime
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "GameplayAutomation"))
import run_gameplay as rg
import delta_pair as dp
import youtube_upload as yt


def hits():
    return [dict(time=t+i, confidence=.91) for t in range(10, 180, 20) for i in range(3)]


class PairTests(unittest.TestCase):
    def test_moment_titles(self):
        templates = json.loads(Path(dp.__file__).with_name("moment_titles.json").read_text(encoding="utf-8"))
        titles = [t.format(count=16, hook="Long Shot") for t in templates]
        self.assertEqual(len(titles), 1000)
        self.assertEqual(len(set(titles)), 1000)
        for title in titles:
            self.assertLessEqual(len(title), 100)
            self.assertNotRegex(title.lower(), r"delta force|weekly|week of|\d{4}|top 10")
        cuts = [{"label": "LONG SHOT"}] * 16
        self.assertEqual(dp.moment_title(cuts, titles[1:]), titles[0])
        self.assertIn("Top 16 Moments | Long Shot", titles[0])

    def test_session_uses_distinct_ranges_and_skips_sparse_footage(self):
        self.assertEqual(dp.session_cuts(hits(), 200), [])
        events = [dict(time=t, confidence=.95) for t in range(10, 1500, 22)]
        cuts = dp.session_cuts(events, 1600)
        self.assertTrue(600 <= dp.length(cuts) <= 720)
        ordered = sorted(cuts, key=lambda cut: cut["start"])
        for left, right in zip(ordered, ordered[1:]):
            self.assertLessEqual(left["end"], right["start"])

    def test_duration_and_orientation_before_upload(self):
        for duration, width, expected in [(599, 1920, False), (600, 1920, True),
                                          (900, 1920, True), (901, 1920, False), (650, 608, False)]:
            data = dict(format=dict(duration=duration), streams=[dict(width=width, height=1080)])
            with patch.object(rg, "media_info", return_value=data):
                self.assertEqual(rg.valid_edit(Path("test.mp4")), expected)

    def test_selection(self):
        full, short = dp.plan([("a", 200, hits()), ("b", 200, hits())])
        self.assertEqual({c["source"] for c in short}, {0, 1})
        self.assertTrue(10 <= dp.length(short) <= 16)
        self.assertTrue(90 <= dp.length(full) <= 270)
        self.assertTrue(all(any(c["source"]==f["source"] and f["start"]<=c["start"]<c["end"]<=f["end"]
                                for f in full) for c in short))
        for i, a in enumerate(full):
            for b in full[i+1:]:
                if a["source"] == b["source"]:
                    self.assertLessEqual(min(a["end"], b["end"]), max(a["start"], b["start"]))

    def test_sparse(self):
        self.assertIsNone(dp.plan([("a", 200, hits()), ("b", 200, [])]))
        self.assertIsNone(dp.plan([("a", 200, hits()[:3]), ("b", 200, hits()[:3])]))

    def test_clutch(self):
        cut = dict(kill_cues=1, fight_score=80)
        self.assertIsNone(dp.score(cut, ""))
        self.assertEqual(dp.score(cut, "overtime score")["label"], "HOLD THE LINE")

    def test_closed_weeks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "Delta Force"
            game.mkdir()
            for day in (13, 14, 17, 20, 21):
                (game/f"Delta Force 2026.12.{day} - capture.mp4").write_bytes(bytes([day]))
            def groups(day, done=()):
                return rg.closed_delta_weeks(root, rg.date(2026,12,day), "2026-12-14", done, set(), set(), 0)
            self.assertEqual(groups(20), [])
            self.assertEqual(len(groups(21)[0][1]), 3)
            self.assertEqual(groups(23), groups(21))
            self.assertEqual(groups(23, {"2026-12-14"}), [])

    def test_weekly(self):
        self.workflow(number=3,weekly=True)

    def workflow(self, enabled=True, local=False, fail=False, number=2, weekly=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "in" / "Delta Force"
            game.mkdir(parents=True)
            for i in range(number):
                (game / f"input{i} 2026.12.1{4+i}.mp4").write_bytes(bytes([i])*300)
            (root / "config.json").write_text(json.dumps({
                "delta_pair_highlights": enabled, "youtube_privacy": "private",
                "delta_weekly_highlights": weekly, "delta_weekly_start": "2026-12-14",
                "full_video_privacy": "private", "upload_full_video": True}))
            def media(path):
                vertical = path.name == "Score-Rush.mp4"
                return {"format": {"duration": float(path.read_text()) if path.parent != game else 900},
                        "streams": [{"codec_type":"video","width":1080 if vertical else 1920,
                                     "height":1920 if vertical else 1080}]}
            def render(sessions, cuts, path, vertical):
                path.parent.mkdir(parents=True)
                path.write_text(str(dp.length(cuts)))
            state = {}
            calls = []
            def full(*args, **kw):
                self.assertEqual(yt._full_title(args[0], kw["title"], args[1]), kw["title"])
                self.assertNotRegex(kw["title"], r"Delta Force|2026|Weekly")
                self.assertNotIn("2026", kw["description"])
                calls.append("full")
                if fail:
                    raise ConnectionError()
                return "parent"
            def short(*args, **kw):
                calls.append(kw["full_video_id"])
                return "short"
            with (patch.object(rg, "ROOT", root), patch.object(rg, "media_info", media),
                  patch.object(rg, "datetime", wraps=rg.datetime) as clock,
                  patch.object(rg, "detect", return_value=[dict(time=t+i, confidence=.91) for t in range(10, 860, 20) for i in range(3)]) as detect,
                  patch.object(rg, "load_feed_templates"), patch.object(dp, "hud_reader", return_value=None),
                  patch.object(dp, "check_render_space"),  # Fake render writes only a duration.
                  patch.object(dp, "render", render),
                  patch.object(dp, "render_long", lambda sessions,cuts,path: render(sessions,cuts,path,False)), patch.object(rg, "run_recording", return_value=("skipped",None)) as old,
                  patch.object(yt, "ready", return_value=True), patch.object(yt, "upload_full_video", full),
                  patch.object(yt, "upload", short), patch.object(yt, "set_full_thumbnail"),
                  patch.object(yt, "set_full_playlist"), patch.object(yt, "_client", side_effect=AssertionError)):
                clock.now.return_value = datetime(2026,12,21,18)
                for _ in range(2 if not fail else 1):
                    rg._run_nightly(root/"in",root/"out",root/"test.sqlite",state,0,not local)
                if weekly:
                    self.assertEqual(calls, ["full","parent"])
                    self.assertEqual(state["_meta"]["delta_weeks"], {"2026-12-14":"queued"})
                    self.assertEqual(old.call_count,3)
                elif enabled and number==2:
                    self.assertEqual(detect.call_count,2)
                    self.assertEqual(old.call_count,0)
                    self.assertEqual(calls, [] if local else ["full"] if fail else ["full","parent"])
                    if local:
                        self.assertTrue(all(v["never_upload"] for k,v in state.items() if k!="_meta"))
                else:
                    self.assertEqual(old.call_count,number)

    def test_local(self):
        self.workflow(local=True)

    def test_publish_once(self):
        self.workflow()

    def test_parent_failure(self):
        self.workflow(fail=True)

    def test_weekly_duration_and_saturday_close(self):
        import game_presets
        dbl_events = [dict(time=60 + i * 80 + j, confidence=0.92) for i in range(12) for j in (0, 1)]
        sessions = [
            ("s1", 1000.0, dbl_events[:12]),
            ("s2", 1000.0, [dict(time=e["time"] - 480, confidence=0.92) for e in dbl_events[12:]]),
        ]
        bounds = {
            idx: {
                f["rank"]: (max(0.0, f["start"] - 15.0), min(dur, f["end"] + 10.0))
                for f in game_presets.delta_force_fights(hs, dur)
            }
            for idx, (_, dur, hs) in enumerate(sessions)
        }
        self.assertIsNone(dp.plan(sessions, weekly=True, extended=True, bounds=bounds))
        sessions *= 2
        bounds.update({2: bounds[0], 3: bounds[1]})
        full, teaser = dp.plan(sessions, weekly=True, extended=True, bounds=bounds)
        archived = {i: game_presets.delta_force_fights(hits, dur)
                    for i, (_, dur, hits) in enumerate(sessions)}
        with patch.object(game_presets, "delta_force_fights", side_effect=AssertionError("rescored archive")):
            self.assertEqual((full, teaser), dp.plan(
                sessions, weekly=True, extended=True, bounds=bounds, archived_fights=archived))
        self.assertGreater(len(full), 10)
        self.assertTrue(600 <= dp.length(full) <= 720)
        self.assertTrue(10 <= dp.length(teaser) <= 69)
        for cut in full:
            lo, hi = bounds[cut["source"]][cut["rank"]]
            self.assertGreaterEqual(cut["start"], lo - 1e-6)
            self.assertLessEqual(cut["end"], hi + 1e-6)
        for i, a in enumerate(full):
            for b in full[i+1:]:
                if a["source"] == b["source"]:
                    self.assertLessEqual(min(a["end"], b["end"]), max(a["start"], b["start"]))

        # Sparse weeks cannot publish an undersized long video.
        short_s = [("s1", 300.0, [dict(time=50, confidence=0.92), dict(time=51, confidence=0.92),
                                  dict(time=180, confidence=0.92), dict(time=181, confidence=0.92)])]
        self.assertIsNone(dp.plan(short_s, weekly=True, extended=True))

        # Verify Saturday close boundary (Sat Dec 12 - Fri Dec 18 closes on Sat Dec 19).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "Delta Force"
            game.mkdir()
            for day in (12, 15, 18, 19):
                (game / f"Delta Force 2026.12.{day} - capture.mp4").write_bytes(bytes([day]))
            fri = rg.closed_delta_weeks(root, rg.date(2026, 12, 18), "2026-12-07", set(), set(), set(), 0, start_day=5)
            sat = rg.closed_delta_weeks(root, rg.date(2026, 12, 19), "2026-12-07", set(), set(), set(), 0, start_day=5)
            self.assertEqual(fri, [])
            self.assertEqual(len(sat), 1)
            self.assertEqual(sat[0][0], "2026-12-12")
            self.assertEqual(len(sat[0][1]), 3)

    def test_old_mode(self):
        self.workflow(enabled=False,local=True)
        self.workflow(number=1,local=True)
