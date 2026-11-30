# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Show picked clips with the speech just before and after them, to see whether they cover the whole point."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
import json
from bench import *
suffix = sys.argv[1] if len(sys.argv) > 1 else "af0a"; n = int(sys.argv[2]) if len(sys.argv) > 2 else 4
c = next(x for x in json.loads(CASES.read_text("utf-8")) if x["job"].endswith(suffix))
tr = analyze.load_transcript(ROOT / "data/jobs" / c["job"] / "transcript.json"); segs = tr["segments"]
for s, e in run_variant(c, "snap", None)[:n]:
    print(f"\n=== clip {s:.0f}s to {e:.0f}s ({e - s:.0f} s)")
    before = [x for x in segs if x["e"] <= s + 0.3 and x["e"] > s - 14][-2:]; inside = [x for x in segs if x["s"] >= s - 0.3 and x["e"] <= e + 0.3]; after = [x for x in segs if x["s"] >= e - 0.3 and x["s"] < e + 14][:2]
    for x in before: print("   before:", x["text"][:140])
    for x in inside[:2]: print("   START >", x["text"][:140])
    if len(inside) > 4: print("   ...")
    for x in inside[-2:]: print("   END   >", x["text"][:140])
    for x in after: print("   after :", x["text"][:140])
