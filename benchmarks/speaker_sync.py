# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Experiment: does lip motion that is in sync with the audio pick the real speaker better than lip motion alone?"""
import json, subprocess, sys
import numpy as np
sys.path.insert(0, "F:/Cliptastic")
from pathlib import Path
from clipsurge import speaker, analyze
from clipsurge.config import FFMPEG
J, CID = sys.argv[1], int(sys.argv[2])
jd = Path("F:/Cliptastic/data/jobs") / J; j = json.load(open(jd / "job.json", encoding="utf-8")); c = next(x for x in j["clips"] if x["id"] == CID)
src = jd / j.get("video", "source.mp4"); fw, fh = j["info"]["width"], j["info"]["height"]
tr = analyze.load_transcript(jd / "transcript.json"); s0, s1 = c["start"], c["end"]
a = speaker.analyse(src, s0, s1, fw, fh, tr["words"])
FPS = speaker.FPS; n = a["n"]
sr = 16000
pcm = subprocess.run([FFMPEG, "-v", "error", "-ss", str(s0), "-t", str(s1 - s0), "-i", str(src), "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], capture_output=True).stdout
x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
hop = int(sr / FPS); env = np.array([np.sqrt(np.mean(x[i * hop:(i + 1) * hop] ** 2)) if (i + 1) * hop <= len(x) else 0 for i in range(n)])
denv = np.abs(np.diff(env, prepend=env[:1]))
def z(v): v = np.nan_to_num(v); return (v - v.mean()) / (v.std() + 1e-9)
print("people", a["ids"], "frames", n)
segs = [sg for sg in tr["segments"] if sg["e"] > s0 and sg["s"] < s1]
for sg in segs:
    f0, f1 = int(max(0, sg["s"] - s0) * FPS), int(min(s1 - s0, sg["e"] - s0) * FPS)
    if f1 - f0 < 6: continue
    row = []
    for i in a["ids"]:
        m = a["scores"][i][f0:f1]
        if np.isnan(m).mean() > 0.5: row.append(f"p{i}: --"); continue
        mm = np.nan_to_num(m)
        c1 = float(np.corrcoef(mm, env[f0:f1])[0, 1]) if mm.std() > 0 else 0
        c2 = float(np.corrcoef(mm, denv[f0:f1])[0, 1]) if mm.std() > 0 else 0
        row.append(f"p{i}: motion {np.nanmean(m):5.2f} sync {c1:+.2f} dsync {c2:+.2f}")
    print(f"{sg['s']-s0:5.1f}-{sg['e']-s0:5.1f} | " + " | ".join(row))
