# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Print the speaker model's talking probability per face, second by second, for part of a clip."""
import json, sys
sys.path.insert(0, "F:/Cliptastic")
import numpy as np
from pathlib import Path
from clipsurge import speaker, analyze, asd
J, CID = sys.argv[1], int(sys.argv[2]); T0, T1 = float(sys.argv[3]), float(sys.argv[4])
jd = Path("F:/Cliptastic/data/jobs") / J; j = json.load(open(jd / "job.json", encoding="utf-8"))
c = next(x for x in j["clips"] if x["id"] == CID); W, H = j["info"]["width"], j["info"]["height"]
tr = analyze.load_transcript(jd / "transcript.json"); src = jd / j.get("video", "source.mp4")
a = speaker.analyse(src, c["start"], c["end"], W, H, tr["words"])
tk = asd.talk(src, c["start"], c["end"], W, H, a, speaker.FPS)
xs = {i: int(np.median([b[0] for b in a["tracks"][i].values()])) for i in a["ids"]}
order = sorted(a["ids"], key=xs.get); F = int(speaker.FPS)
print("sec  " + "  ".join(f"face{i}@x{xs[i]}" for i in order))
for s in range(int(T0), int(T1)):
    print(f"{s:3d}  " + "  ".join(f"{np.nanmean(tk[i][s * F:(s + 1) * F]):10.2f}" for i in order))
