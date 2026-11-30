# Copyright (c) 2026 unlimitedera. All Rights Reserved.
import sys, time, json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import clipsurge.config
from faster_whisper import WhisperModel
wav = str(ROOT / "data/_patch/ar/norm.wav")
M = {"A large-v3 (current)": "Systran/faster-whisper-large-v3", "B dialectal-v2": "SohailElsek/whisper-large-v3-arabic-dialectal-v2-ct2"}
out = {}
for n, r in M.items():
    m = WhisperModel(r, device="cuda", compute_type="float16"); t = time.time()
    segs, _ = m.transcribe(wav, language="ar", beam_size=8, condition_on_previous_text=False, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500})
    out[n] = [(round(s.start), s.text.strip()) for s in segs]; print(n, len(out[n]), "segments", round(time.time() - t), "s", flush=True); del m
json.dump(out, open(ROOT / "data/arabic_bench/real_video.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
a, b = out.values()
for i in range(min(14, len(a))): print(f"{a[i][0]:>4}s A: {a[i][1]}\n      B: {next((t for s, t in b if abs(s - a[i][0]) <= 3), '-')}")
