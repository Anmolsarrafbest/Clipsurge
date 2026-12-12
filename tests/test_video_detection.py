import os
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("CLIPSURGE_LEARN_DIR", tempfile.mkdtemp(prefix="cs_vtest_"))

from clipsurge import analyze, extras, senses


class TestVideoDetection(unittest.TestCase):
    def test_analyze_frames_cutscene_menu_and_flash(self):
        # 30 frames (1 fps):
        # 0..9: active gameplay (bright corners/HUD + varied middle)
        # 10..17: letterbox cutscene (dark top/bottom bands, active middle)
        # 18..22: frozen static menu (identical frames)
        # 23..29: gameplay + sudden bright flash at t=25
        rng = np.random.RandomState(42)
        frames = np.zeros((30, 90, 160, 3), dtype=np.uint8)
        for t in range(30):
            if 10 <= t <= 17:
                # Letterbox cutscene: black top/bottom bars, active middle
                frames[t, 14:76, :, :] = rng.randint(60, 200, (62, 160, 3), dtype=np.uint8)
            elif 18 <= t <= 22:
                # Frozen menu
                if t == 18:
                    menu_img = rng.randint(80, 120, (90, 160, 3), dtype=np.uint8)
                frames[t] = menu_img
            else:
                frames[t] = rng.randint(40, 140, (90, 160, 3), dtype=np.uint8)
                # Persistent HUD in top-left corner during gameplay
                frames[t, 2:14, 2:24, :] = 220
        # Sudden burst flash at t=25
        frames[25] = np.clip(frames[25].astype(np.int32) + 120, 0, 255).astype(np.uint8)

        vs = senses.analyze_frames(frames, duration=29.0, fps=1)
        self.assertGreater(float(vs["cutscene"][12:17].mean()), 0.7)
        self.assertGreater(float(vs["menu"][19:22].mean()), 0.7)
        self.assertGreater(float(vs["flash"][25]), 0.25)

    def test_visual_state_batches_preserve_boundary_context(self):
        rng = np.random.default_rng(42)
        frames = rng.integers(35, 160, (265, 30, 48, 3), dtype=np.uint8)
        frames[118:122] = frames[117]
        frames[239] = 240
        for fps in (0.5, 1, 2):
            expected = senses._visual_summary(senses._frame_signals(frames, fps), None, fps)
            actual = senses.analyze_frames(iter(frames), fps=fps)
            for name in expected:
                np.testing.assert_array_equal(actual[name], expected[name])

    def test_ocr_ignores_negative_and_substring_hits(self):
        for text in ("space", "interface", "skill points", "No victory", "DEFEAT"):
            with self.subTest(text=text):
                self.assertFalse(extras.classify_ocr_lines([([], text, .98)])[0])

    def test_classify_ocr_lines(self):
        # Kill banner + big damage
        res_kill = [
            ([[10, 50], [100, 50], [100, 70], [10, 70]], "SQUAD WIPE", 0.95),
            ([[200, 200], [280, 200], [280, 230], [200, 230]], "84520", 0.92),
        ]
        k, d, st, mn, tags = extras.classify_ocr_lines(res_kill, frame_h=540)
        self.assertTrue(k)
        self.assertTrue(d)
        self.assertFalse(mn)
        self.assertTrue(any("squad wipe" in t for t in tags))

        # Subtitle in lower third
        res_story = [
            ([[100, 420], [500, 420], [500, 460], [100, 460]], "You were never supposed to find this place", 0.95),
        ]
        k, d, st, mn, tags = extras.classify_ocr_lines(res_story, frame_h=540)
        self.assertTrue(st)
        self.assertFalse(mn)
        self.assertIn("dialogue", tags)

        # Settings menu
        res_menu = [
            ([[50, 40], [200, 40], [200, 80], [50, 80]], "Graphics Settings", 0.98),
        ]
        k, d, st, mn, tags = extras.classify_ocr_lines(res_menu, frame_h=540)
        self.assertTrue(mn)
        self.assertIn("menu", tags)

    def test_find_moments_picks_silent_kill_and_keeps_loud_climax(self):
        # 240s video: quiet at 40-60s (silent kill + big damage), loud at 150-165s (climax music/Hindi banter),
        # and a static menu at 100-120s.
        dur = 240
        segs = [{"s": i * 8.0, "e": (i + 1) * 8.0, "text": f"normal walk part {i}"} for i in range(30)]
        tr = {"language": "hi", "segments": segs, "words": []}
        en = np.full(dur + 1, 0.05)
        en[150:165] = 0.95  # climax / loud Hindi reaction

        ocr_kill = np.zeros(dur + 1, dtype=np.float32)
        ocr_kill[48:52] = 1.5
        ocr_damage = np.zeros(dur + 1, dtype=np.float32)
        ocr_damage[49:52] = 1.2
        menu = np.zeros(dur + 1, dtype=np.float32)
        menu[96:122] = 1.0

        sig = {
            "ocr_kill": ocr_kill,
            "ocr_damage": ocr_damage,
            "menu": menu,
            "ocr_tags": {50: ["kill", "84520 dmg"]},
        }
        out = analyze.find_moments(
            None, tr, dur, "gaming", 3, 15, 35, lambda *_: None,
            energy=en, opts={"semantic": False}, sig=sig,
        )
        self.assertGreaterEqual(len(out), 2)
        has_silent_kill = any(m["start"] <= 52 and m["end"] >= 48 for m in out)
        has_loud_climax = any(m["start"] <= 165 and m["end"] >= 150 for m in out)
        has_menu = any(m["start"] >= 96 and m["end"] <= 122 for m in out)
        self.assertTrue(has_silent_kill, f"Expected silent kill in {out}")
        self.assertTrue(has_loud_climax, f"Expected loud climax in {out}")
        self.assertFalse(has_menu, f"Menu should be penalized, got {out}")

    def test_hindi_banter_energy_and_laughter_are_detected(self):
        # Verify Devanagari & Hinglish hype/hook regexes + energy + sound_laugh/shout
        self.assertTrue(analyze.HYPE.search("अरे भाई क्या बात है, बच गया!"))
        self.assertTrue(analyze.HYPE.search("arre bhai mar gaya ye toh clutch tha"))
        self.assertTrue(analyze.HOOK.search("क्या देखा तुमने अभी?"))

        dur = 180
        segs = [{"s": i * 10.0, "e": (i + 1) * 10.0, "text": f"हम लोग बस चल रहे हैं {i}"} for i in range(18)]
        segs[11]["text"] = "अरे भाई देखो वो उड़ गया मर गया हाहा"
        segs[12]["text"] = "बच गया ओ भाई क्या बात है"
        tr = {"language": "hi", "segments": segs, "words": []}
        en = np.full(dur + 1, 0.05)
        en[110:128] = 0.85
        laugh = np.zeros(dur + 1, dtype=np.float32)
        laugh[114:120] = 0.9
        shout = np.zeros(dur + 1, dtype=np.float32)
        shout[115:118] = 0.7
        out = analyze.find_moments(
            None, tr, dur, "gaming", 2, 15, 35, lambda *_: None,
            energy=en, opts={"semantic": False}, sig={"sound_laugh": laugh, "sound_shout": shout},
        )
        self.assertTrue(any(m["start"] <= 125 and m["end"] >= 110 for m in out), f"Expected Hindi reaction in {out}")

    def test_adaptive_ocr_sampling_and_visual_metadata(self):
        menu_mask = np.zeros(30, dtype=np.float32)
        menu_mask[10:15] = 1.0
        active_mask = np.zeros(30, dtype=bool)
        active_mask[20:25] = True
        # Calm gameplay at t=0 -> True; t=2 -> False (needs 5.0s); t=5 -> True
        self.assertTrue(extras._should_ocr_frame(0.0, -99.0, active_mask, menu_mask, base_step=5.0, dense_step=1.5))
        self.assertFalse(extras._should_ocr_frame(2.0, 0.0, active_mask, menu_mask, base_step=5.0, dense_step=1.5))
        self.assertTrue(extras._should_ocr_frame(5.0, 0.0, active_mask, menu_mask, base_step=5.0, dense_step=1.5))
        # Menu frame skipped even if enough time passed
        self.assertFalse(extras._should_ocr_frame(12.0, 0.0, active_mask, menu_mask, base_step=5.0, dense_step=1.5))
        # Active window allows dense 1.5s sampling
        self.assertTrue(extras._should_ocr_frame(21.5, 20.0, active_mask, menu_mask, base_step=5.0, dense_step=1.5))

        # Verify visual metadata is preserved in find_moments output
        dur = 120
        segs = [{"s": i * 10.0, "e": (i + 1) * 10.0, "text": f"line {i}"} for i in range(12)]
        tr = {"language": "en", "segments": segs, "words": []}
        en = np.full(dur + 1, 0.1)
        ocr_kill = np.zeros(dur + 1, dtype=np.float32)
        ocr_kill[30:34] = 2.0
        out = analyze.find_moments(
            None, tr, dur, "gaming", 2, 15, 35, lambda *_: None,
            energy=en, opts={"semantic": False}, sig={"ocr_kill": ocr_kill, "ocr_tags": {31: ["headshot"]}},
        )
        self.assertTrue(any("kill" in (m.get("visual") or "") for m in out), f"Expected visual metadata in {out}")


if __name__ == "__main__":
    unittest.main()
