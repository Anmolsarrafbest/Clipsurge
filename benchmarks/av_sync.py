# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Prototype: audio-visual sync. Which face's mouth moves in time with the sound, per 3 s window."""
import json, sys, subprocess
sys.path.insert(0, "F:/Cliptastic")
import numpy as np, cv2
from pathlib import Path
from clipsurge import speaker, analyze
from clipsurge.config import FFMPEG
J, CID = sys.argv[1], int(sys.argv[2])
jd = Path("F:/Cliptastic/data/jobs") / J; j = json.load(open(jd / "job.json", encoding="utf-8"))
c = next(x for x in j["clips"] if x["id"] == CID); W, H = j["info"]["width"], j["info"]["height"]
tr = analyze.load_transcript(jd / "transcript.json"); src = jd / "source.mp4"; s0, s1 = c["start"], c["end"]
a = speaker.analyse(src, s0, s1, W, H, tr["words"])
FPS = 25; SC = 960 / W; w2, h2 = 960, int(H * SC) // 2 * 2
p = subprocess.Popen([FFMPEG, "-v", "error", "-ss", str(s0), "-t", str(s1 - s0), "-i", str(src), "-vf", f"fps={FPS},scale={w2}:{h2}", "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE)
ids = a["ids"]
def boxat(i, t):
    tk = a["tracks"][i]; f = int(round(t * speaker.FPS))
    ks = [k for k in tk if abs(k - f) <= 3]
    if not ks: return None
    return tk[min(ks, key=lambda k: abs(k - f))]
mot = {i: [] for i in ids}; opn = {i: [] for i in ids}; prev = {}
n = 0
while True:
    buf = p.stdout.read(w2 * h2)
    if len(buf) < w2 * h2: break
    g = np.frombuffer(buf, np.uint8).reshape(h2, w2); t = n / FPS; n += 1
    for i in ids:
        b = boxat(i, t)
        if b is None: mot[i].append(np.nan); opn[i].append(np.nan); prev.pop(i, None); continue
        x, y, bw, bh = [v * SC for v in b]
        cx, cy = x + bw / 2, y + bh * 0.78; hw, hh = bw * 0.28, bh * 0.14
        x1, x2, y1, y2 = int(max(0, cx - hw)), int(min(w2, cx + hw)), int(max(0, cy - hh)), int(min(h2, cy + hh))
        if x2 - x1 < 6 or y2 - y1 < 4: mot[i].append(np.nan); opn[i].append(np.nan); continue
        r = cv2.resize(g[y1:y2, x1:x2], (32, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
        r = (r - r.mean()) / (r.std() + 1e-6)
        mot[i].append(float(np.mean(np.abs(r - prev[i]))) if i in prev else np.nan); prev[i] = r
        opn[i].append(float(np.mean(r < -1.0)))       # share of dark pixels: open mouth
sr = 16000
pcm = subprocess.run([FFMPEG, "-v", "error", "-ss", str(s0), "-t", str(s1 - s0), "-i", str(src), "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], capture_output=True).stdout
xa = np.frombuffer(pcm, np.int16).astype(np.float32); hop = sr // FPS
env = np.array([np.sqrt(np.mean(xa[k * hop:(k + 1) * hop] ** 2)) if (k + 1) * hop <= len(xa) else 0 for k in range(n)])
env = np.log(env + 30)
def hp(v, k=int(0.6 * FPS)):
    v = np.array(v, float); m = np.isnan(v); v2 = np.where(m, np.nanmean(v) if (~m).any() else 0, v)
    return v2 - np.convolve(v2, np.ones(k) / k, mode="same"), m
E, _ = hp(env)
xs = {i: int(np.median([b[0] for b in a["tracks"][i].values()])) for i in ids}
order = sorted(ids, key=xs.get); print("faces left->right:", order)
for name, S in (("open", opn), ("motion", mot)):
    for i in order:
        v, m = hp(S[i]); ok = ~m
        cs = []
        for lag in range(-15, 16):
            e1 = np.roll(E, lag); cs.append(np.corrcoef(v[ok], e1[ok])[0, 1])
        k = int(np.nanargmax(cs)); print(f"{name:6s} face {i} best lag {(k - 15) * 40:+d} ms corr {cs[k]:+.3f} | at 0: {cs[15]:+.3f}")
# save an ROI picture at 10 s
import subprocess as sp
raw = sp.run([FFMPEG, "-v", "error", "-ss", str(s0 + 10), "-i", str(src), "-frames:v", "1", "-vf", f"scale={w2}:{h2}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True).stdout
im = np.frombuffer(raw, np.uint8).reshape(h2, w2, 3).copy()
for i in ids:
    b = boxat(i, 10.0)
    if b is None: continue
    x, y, bw, bh = [v * SC for v in b]; cx, cy = x + bw / 2, y + bh * 0.78; hw, hh = bw * 0.28, bh * 0.14
    cv2.rectangle(im, (int(x), int(y)), (int(x + bw), int(y + bh)), (0, 255, 0), 1); cv2.rectangle(im, (int(cx - hw), int(cy - hh)), (int(cx + hw), int(cy + hh)), (0, 0, 255), 2)
cv2.imwrite(r"C:\Users\omar-\AppData\Local\hermes\cache\scratch\spk\roi.jpg", im)
