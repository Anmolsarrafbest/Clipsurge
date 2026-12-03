# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Extra signals from the sound and the picture, no AI chat model needed.
  sounds(): laughter, crowd (applause and cheering), shouting, bangs (gunshots and explosions), per second, from YAMNet (Apache-2.0).
  motion(): how much the picture changes each second, and where scene cuts happen."""
import csv, os, shutil, subprocess, threading
from pathlib import Path
import numpy as np
from .config import DATA, FFMPEG

DIR = Path(os.environ.get("CLIPSURGE_SOUND_DIR") or (DATA / "models" / "sound")); _S = {}; _lock = threading.Lock()
GROUPS = {"laugh": ["Laughter", "Giggle", "Snicker", "Belly laugh", "Chuckle, chortle"],
          "crowd": ["Applause", "Clapping", "Cheering", "Crowd", "Hubbub, speech noise, speech babble"],
          "shout": ["Screaming", "Shout", "Yell", "Bellow", "Whoop", "Battle cry"],
          "bang": ["Gunshot, gunfire", "Explosion", "Machine gun", "Burst, pop", "Fusillade"]}

def _load():
    with _lock:
        if _S: return _S
        if not (DIR / "yamnet.onnx").exists():
            from huggingface_hub import hf_hub_download
            DIR.mkdir(parents=True, exist_ok=True)
            for f in ("yamnet.onnx", "yamnet_class_map.csv"): shutil.copy(hf_hub_download("zeropointnine/yamnet-onnx", f), DIR / f)
        import onnxruntime as ort
        names = [r[2] for r in list(csv.reader(open(DIR / "yamnet_class_map.csv", encoding="utf-8")))[1:]]
        _S.update(sess=ort.InferenceSession(str(DIR / "yamnet.onnx"), providers=["CPUExecutionProvider"]),
                  idx={g: [names.index(n) for n in ns if n in names] for g, ns in GROUPS.items()}); return _S

def sounds(wav_path, duration=None):
    """{'laugh','crowd','shout','bang': array per second in 0..1}. wav: 16 kHz mono."""
    import wave
    s = _load(); name = s["sess"].get_inputs()[0].name
    CH = 16000 * 600                     # 10 minutes at a time (exactly 1250 steps of 0.48 s), so a 24 hour stream fits in memory
    with wave.open(str(wav_path)) as w:
        total = w.getnframes(); n = int(duration or total / 16000) + 1
        out = {g: np.zeros(n) for g in s["idx"]}
        for off in range(0, total, CH):
            a = np.frombuffer(w.readframes(CH), dtype=np.int16).astype(np.float32) / 32768
            if len(a) < 16000: break
            sc = s["sess"].run(None, {name: a})[0]                                               # one row per 0.48 s
            t = np.minimum((off / 16000 + np.arange(len(sc)) * 0.48).astype(int), n - 1)
            for g, ix in s["idx"].items():
                np.maximum.at(out[g], t, sc[:, ix].max(axis=1))
    return out

def motion(video, duration, fps=2):
    """(change per second 0..1, scene-cut seconds). Reads the picture at 64x36 grey, so it is cheap even for 4K."""
    p = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(video), "-an", "-vf", f"fps={fps},scale=64:36:flags=area,format=gray", "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **__import__('clipsurge.osx', fromlist=['bg']).bg())
    prev, diffs = None, []
    fs = 64 * 36
    while True:
        b = p.stdout.read(fs)
        if len(b) < fs: break
        f = np.frombuffer(b, dtype=np.uint8).astype(np.float32)
        if prev is not None: diffs.append(float(np.abs(f - prev).mean()) / 255)
        prev = f
    p.wait(); d = np.array(diffs) if diffs else np.zeros(1)
    n = int(duration) + 1; per = np.zeros(n); cnt = np.zeros(n)
    for i, v in enumerate(d):
        k = min(n - 1, int((i + 1) / fps)); per[k] = max(per[k], v); cnt[k] += 1
    med = np.median(d) + 1e-4; cuts = [int((i + 1) / fps) for i, v in enumerate(d) if v > max(0.12, 6 * med)]
    return per, cuts
