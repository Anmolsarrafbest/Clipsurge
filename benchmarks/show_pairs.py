# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Print old and new versions of the same clip side by side so a person can judge: first and last lines of each, plus the lines the new version added."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
from bench import *
from boundaries import VARIANTS
new = sys.argv[1]; shown = 0; want = int(sys.argv[2]) if len(sys.argv) > 2 else 8
for c in json.loads(CASES.read_text("utf-8")):
    if c["lang"] == "ar": continue
    tr = analyze.load_transcript(ROOT / "data/jobs" / c["job"] / "transcript.json"); en = energy_of(c); segs = tr["segments"]
    O = analyze.find_moments(None, tr, len(en), c["mode"], 5, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS["snap"])
    N = analyze.find_moments(None, tr, len(en), c["mode"], 5, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS[new])
    for n in N:
        o = max(O, key=lambda o: max(0, min(o["end"], n["end"]) - max(o["start"], n["start"])))
        if max(0, min(o["end"], n["end"]) - max(o["start"], n["start"])) < 8 or (abs(o["start"] - n["start"]) < 0.5 and abs(o["end"] - n["end"]) < 0.5): continue
        t = lambda a, b: [x["text"] for x in segs if x["s"] >= a - 0.3 and x["e"] <= b + 0.3]
        ot, nt = t(o["start"], o["end"]), t(n["start"], n["end"])
        print(f"\n--- {c['title'][:28]} | old {o['start']:.0f}-{o['end']:.0f} ({o['end']-o['start']:.0f}s)  new {n['start']:.0f}-{n['end']:.0f} ({n['end']-n['start']:.0f}s)")
        print("  OLD starts:", (ot[0] if ot else "")[:110]); print("  OLD ends  :", (ot[-1] if ot else "")[-110:])
        print("  NEW starts:", (nt[0] if nt else "")[:110]); print("  NEW ends  :", (nt[-1] if nt else "")[-110:])
        shown += 1
        if shown >= want: sys.exit()
