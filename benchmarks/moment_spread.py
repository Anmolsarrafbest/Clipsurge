# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Where in a long video do the moment scores come from? Re-runs find_moments without the AI and prints, per hour,
how many top candidates fall there and the average of every scoring feature. Usage: moment_spread.py JOB"""
import json, sys, time
sys.path.insert(0, "F:/Cliptastic")
import numpy as np
from pathlib import Path
from clipsurge import analyze, settings, extras
J = sys.argv[1]
jd = Path("F:/Cliptastic/data/jobs") / J; j = json.load(open(jd / "job.json", encoding="utf-8")); st = j["settings"]
tr = analyze.load_transcript(jd / "transcript.json"); dur = j["info"]["duration"]
src = jd / (j.get("video") or j.get("sound"))
real = settings.get
settings.get = lambda: {**real(), "features": {**real()["features"], "llm_rating": False}}
t = time.time(); energy = analyze.audio_energy(src); print(f"energy {time.time() - t:.0f}s")
extra = []
if len(sys.argv) > 2 and sys.argv[2] == "chat":
    c = extras.chat_signal(j["source"], jd, dur, print)
    if c is not None: extra.append(c)
t = time.time()
clips = analyze.find_moments(src, tr, dur, st["mode"], 10, float(st["minlen"]), float(st["maxlen"]), print, extra, None, energy, j.get("brief"), j.get("project"), tr.get("language"))
print(f"find_moments {time.time() - t:.0f}s")
C = analyze._LAST
H = int(dur // 3600) + 1
top = sorted(C, key=lambda c: -c.get("heur_raw", c["heur"]))[:60]
print("top-60 candidates per hour:", [sum(1 for c in top if int(c["s"] // 3600) == h) for h in range(H)])
print("picked clips (h):", sorted(round(c["start"] / 3600, 2) for c in clips))
names = ["peak", "mean", "kw", "wps", "hook", "brief", "prompt", "len", "ext", "sem", "snd", "mot"]
F = np.array([c["feat"] for c in C]); hr = np.array([int(c["s"] // 3600) for c in C]); heur = np.array([c["heur"] for c in C])
print("hour  n    heur  " + " ".join(f"{n[:6]:>6}" for n in names[:F.shape[1]]))
for h in range(H):
    m = hr == h
    if m.any(): print(f"{h:4d} {m.sum():4d} {heur[m].mean():6.1f}  " + " ".join(f"{v:6.2f}" for v in F[m].mean(0)))
print("top 15:")
for c in top[:15]:
    print(f"  {c['s'] / 3600:5.2f}h heur {c['heur']:5.1f} feat {[round(v, 2) for v in c['feat']]} sem_i {round(c.get('_si', 0), 2)}")
