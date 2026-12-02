# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Print voice turns and per-face lip motion for one clip (speaker debugging)."""
import json, sys
sys.path.insert(0, "F:/Cliptastic")
import numpy as np
from pathlib import Path
from clipsurge import speaker, analyze, voice
J, CID = sys.argv[1], int(sys.argv[2])
jd = Path("F:/Cliptastic/data/jobs") / J; j = json.load(open(jd / "job.json", encoding="utf-8"))
c = next(x for x in j["clips"] if x["id"] == CID); info = j["info"]; tr = analyze.load_transcript(jd / "transcript.json"); src = jd / "source.mp4"
a = speaker.analyse(src, c["start"], c["end"], info["width"], info["height"], tr["words"])
turns = voice.diarize(src, c["start"], c["end"], tr["words"], duration=info["duration"]); vf = voice.frames(turns, a["n"], speaker.FPS)
F = int(speaker.FPS)
print("voice per second:", "".join(str(v) if v >= 0 else "." for v in vf[::F]))
for i in a["ids"]:
    s = a["scores"][i]
    x = int(np.median([b[0] + b[2] / 2 for b in a["tracks"][i].values()]))
    print(f"face {i} x{x} seen {np.mean(~np.isnan(s)):.2f}:", " ".join(("-" if np.all(np.isnan(s[k:k + F])) else f"{np.nanmean(s[k:k + F]):.0f}") for k in range(0, a["n"], F)))
for v in sorted(set(vf.tolist()) - {-1}):
    on = vf == v; off = (vf >= 0) & (vf != v)
    print("voice", v, "frames", int(on.sum()), {i: (round(float(np.nanmean(a["scores"][i][on])), 2), round(float(np.nanmean(a["scores"][i][off])), 2) if off.any() else None) for i in a["ids"]})
