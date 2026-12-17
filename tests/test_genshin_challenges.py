import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "GameplayAutomation"))
sys.path.insert(0, str(ROOT))

import run_gameplay
import youtube_upload
from clipsurge.game_signals import classify_genshin_challenge, is_menu

presets = run_gameplay.game_presets


class TestGenshinChallenges(unittest.TestCase):
    def test_mode_markers_and_setup_text(self):
        self.assertEqual(classify_genshin_challenge(["Floor 12", "Chamber 3", "Second Half"]), "spiral-abyss")
        self.assertEqual(classify_genshin_challenge(["ImaginariumTheater", "Act 9"]), "imaginarium-theater")
        self.assertIsNone(classify_genshin_challenge(["Act 2", "Performance", "Floor 2"]))
        self.assertTrue(is_menu(["PartySetup", "Select Character"]))
        self.assertTrue(is_menu(["Benediction of the Abyss"]))
        self.assertTrue(is_menu(["Brilliant Blessing"]))

    def test_late_flash_gets_ocr_and_menu_frame_cannot_verify_damage(self):
        timestamp = None
        frame = np.zeros((540, 960, 3), dtype=np.uint8)

        def sample(when):
            nonlocal timestamp
            timestamp = when
            return frame

        def read(region):
            lines = []
            if region.shape[:2] == (120, 640):
                lines = ["Imaginarium Theater", "Act 9"]
                if timestamp == 33:
                    lines.append("Confirm Lineup")
            if region.shape[:2] == (370, 560) and int(timestamp) in (33, 88):
                x = 25 if timestamp == 88 else 34
                return [([[x, 20], [x + 20, 20], [x + 20, 40], [x, 40]], "142500", .99)], None
            return [([], line, .99) for line in lines], None

        flash = np.zeros(110)
        flash[[33, 88]] = .9
        scan = {}
        damage, _ = presets.scan_genshin_samples(
            sample, read, 110, [{"time": 10}], visual={"flash": flash}, challenge_scan=scan,
        )
        self.assertEqual(scan["challenge_type"], "imaginarium-theater")
        self.assertEqual(scan["menus"], [(30, 36)])
        self.assertEqual([(row["time"], row["verified"]) for row in damage], [(88, True)])

    def test_multiple_quality_windows_and_menu_boundaries(self):
        scan = {
            "challenge_type": "spiral-abyss", "menus": [(40, 65)], "stages": [(2, 11), (65, 12)],
            "markers": [2, 65], "bursts": [12, 22, 45, 50, 82, 93, 145],
        }
        damage = [{"time": t, "observed": amount, "verified": True}
                  for t, amount in [(25, 52000), (50, 999999), (92, 142500)]]
        story = [{"time": 95, "reason": "floor cleared", "verified": True}]
        clips = presets.genshin_challenge_highlights(scan, damage, story, [], [.8] * 320, 160)
        self.assertEqual([clip["verified_damage"] for clip in clips], [142500, 52000])
        self.assertEqual([clip["stage"] for clip in clips], [12, 11])
        for clip in clips:
            self.assertLess(clip["length"], 120)
            self.assertTrue(clip["start"] >= 65 or clip["start"] + clip["length"] <= 40)
        self.assertIn("Floor 12 — 142,500 Damage", presets.genshin_challenge_metadata("spiral-abyss", clips[0])["title"])

    def test_original_upload_and_links_with_or_without_shorts(self):
        cases = [
            ("spiral-abyss", True, None),
            ("imaginarium-theater", True, "My Genshin Runs"),
            ("imaginarium-theater", False, None),
        ]
        for challenge, with_shorts, override in cases:
            with self.subTest(challenge=challenge, with_shorts=with_shorts), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                game = root / "input" / "Genshin Impact"
                game.mkdir(parents=True)
                source = game / "recording.mp4"
                source.write_bytes(b"original source")
                config = {"youtube_privacy": "private", "upload_full_video": True}
                if override:
                    config["genshin_challenge_playlist"] = override
                (root / "config.json").write_text(json.dumps(config))
                playlist_name = override or "Genshin Impact"
                label = presets.GENSHIN_CHALLENGES[challenge]
                order = []

                def cues(*args, challenge_scan):
                    challenge_scan.update(challenge_type=challenge, menus=[], stages=[(3, 8)],
                                          markers=[3, 90], bursts=[])
                    times = (25, 90) if with_shorts else ()
                    return [{"time": t, "observed": 40000 + t, "verified": True} for t in times], []

                def render(_source, destination, start, length, **kwargs):
                    self.assertTrue(kwargs["challenge"])
                    destination.write_bytes(f"clip {start}".encode())

                def upload_short(*args, **kwargs):
                    order.append("short")
                    return f"S{len(order)}"

                def upload_full(path, *args, **kwargs):
                    order.append("full")
                    self.assertEqual(path, source)
                    self.assertEqual(path.read_bytes(), b"original source")
                    self.assertEqual(kwargs["playlist_name"], playlist_name)
                    self.assertIn(f"{label} Full Run", kwargs["title"])
                    self.assertIn("#" + label.replace(" ", ""), kwargs["description"])
                    kwargs["on_uploaded"]("FULL")
                    return "FULL"

                def probe(path):
                    return {"format": {"duration": "140" if path == source else "25"},
                            "streams": [{"codec_type": "video", "width": 1920, "height": 1080}]}

                with (
                    mock.patch.object(run_gameplay, "ROOT", root),
                    mock.patch.object(run_gameplay, "media_info", side_effect=probe),
                    mock.patch.object(run_gameplay, "general_candidates", return_value=[]),
                    mock.patch.object(run_gameplay, "check_render_space"),
                    mock.patch.object(presets, "genshin_cues", side_effect=cues),
                    mock.patch.object(presets, "render", side_effect=render),
                    mock.patch.object(youtube_upload, "ready", return_value=True),
                    mock.patch.object(youtube_upload, "upload", side_effect=upload_short),
                    mock.patch.object(youtube_upload, "upload_full_video", side_effect=upload_full),
                    mock.patch.object(youtube_upload, "set_full_playlist") as playlist,
                    mock.patch.object(youtube_upload, "set_full_thumbnail") as thumbnail,
                    mock.patch.object(youtube_upload, "link_full_video_in_short", return_value=True) as link,
                ):
                    args = (root / "input", root / "exports", root, 0, True)
                    self.assertEqual(run_gameplay.run_nightly(*args), 0)
                    self.assertEqual(run_gameplay.run_nightly(*args), 0)
                    playlist.assert_called_once_with("FULL", playlist_name, "private")
                    thumbnail.assert_called_once()
                    self.assertIn(label, thumbnail.call_args.kwargs["title"])
                    self.assertEqual(order, ["short", "short", "full"] if with_shorts else ["full"])
                    self.assertEqual(link.call_args_list, [
                        mock.call("S1", "FULL"), mock.call("S2", "FULL"),
                    ] if with_shorts else [])
                state = run_gameplay.load_state(root / run_gameplay.LEDGER_FILENAME)
                self.assertEqual(state[str(source).casefold()]["challenge_type"], challenge)
                if challenge == "spiral-abyss":
                    shorts = sorted((item for item in state.values() if item.get("youtube_id")),
                                    key=lambda item: item["lead_seconds"])
                    self.assertEqual([item["opening_variant"] for item in shorts], ["tight", "standard"])
                    self.assertEqual([item["first_hit_offset"] for item in shorts], [1, 15])
                    self.assertEqual([item["crop_mode"] for item in shorts], ["centered-9:16"] * 2)
                    self.assertEqual(state["_meta"]["abyss_openings_assigned"], 2)
                    for short in shorts:
                        sidecar = json.loads(Path(short["reel"]).with_name("source.json").read_text(encoding="utf-8"))
                        self.assertEqual(short["uploaded_at"], sidecar["uploaded_at"])
                        self.assertEqual(short["youtube_id"], sidecar["youtube_id"])


if __name__ == "__main__":
    unittest.main()
