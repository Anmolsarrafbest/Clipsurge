# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Word timing of the Arabic dialect model on the real video sample, before and after the repair."""
import sys; from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import clipsurge.config, numpy as np
from faster_whisper import WhisperModel
from clipsurge import analyze
m = WhisperModel("SohailElsek/whisper-large-v3-arabic-dialectal-v2-ct2", device="cuda", compute_type="float16")
segs, _ = m.transcribe(str(ROOT / "data/_patch/ar/norm.wav"), language="ar", beam_size=8, condition_on_previous_text=False, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500}, word_timestamps=True)
b = a = 0; total = fixed = 0; long_b = long_a = 0
for s in segs:
    w = [(x.word.strip(), x.start, x.end) for x in s.words]; r, f = analyze.repair_word_times(s.start, s.end, w); fixed += f
    total += len(w); b += sum(1 for _, x, y in w if y - x < 0.02); a += sum(1 for _, x, y in r if y - x < 0.02)
    long_b += sum(1 for _, x, y in w if y - x > 2.0); long_a += sum(1 for _, x, y in r if y - x > 2.0)
print(f"words {total}  segments repaired {fixed}   zero-length words {b} -> {a}   words longer than 2 s {long_b} -> {long_a}")
segs, _ = m.transcribe(str(ROOT / "data/_patch/ar/norm.wav"), language="ar", beam_size=8, condition_on_previous_text=False, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500}, word_timestamps=True)
segs = list(segs); d = np.array([float(w.end) - float(w.start) for s in segs for w in s.words])
print("segments", len(segs), "words", len(d), "median %.2f max %.2f" % (np.median(d), d.max()), "under 0.02s:", int((d < 0.02).sum()), "under 0.05s:", int((d < 0.05).sum()), "under 0.1s:", int((d < 0.1).sum()))
