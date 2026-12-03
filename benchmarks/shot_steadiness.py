# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Multi-camera steadiness: per clip, the source's camera cuts and what the speaker crop does on each shot.
    python benchmarks/shot_steadiness.py JOB_ID [clip ids...]
Counts how often the picture changes in the finished clip, and how many of those changes the source did not have
(our own crop jumps and layout flips between face and full frame)."""
import json, sys
sys.path.insert(0, __file__.rsplit("benchmarks", 1)[0])
from clipsurge import speaker
from clipsurge.config import JOBS
import cv2

def summary(segs, cuts_s, dur):
    kinds = ["fit" if s["box"] is None else f"p{s['id']}" for s in segs]
    zooms = sum(1 for k in range(1, len(segs)) if abs(segs[k]["crop"][3] - segs[k - 1]["crop"][3]) > 0.1 * segs[k - 1]["crop"][3])
    changes = [segs[k]["t0"] for k in range(1, len(segs)) if kinds[k] != kinds[k - 1] or
               (segs[k]["box"] and segs[k - 1]["box"] and abs(segs[k]["box"][0] - segs[k - 1]["box"][0]) > 40)]
    flips = sum(1 for k in range(1, len(kinds)) if (kinds[k] == "fit") != (kinds[k - 1] == "fit"))
    ours = [t for t in changes if min((abs(t - c) for c in cuts_s), default=9) > 0.15]
    short = [s for s in segs if s["t1"] - s["t0"] < 1.0]
    return {"source cuts": len(cuts_s), "picture changes": len(changes), "zoom jumps": zooms, "face<->full flips": flips,
            "changes not on a source cut": len(ours), "shown < 1 s": len(short), "per min": round(len(changes) / dur * 60, 1),
            "sequence": " ".join(f"{k}:{s['t1'] - s['t0']:.1f}" for k, s in zip(kinds, segs))}

if __name__ == "__main__":
    jid = sys.argv[1]; want = [int(x) for x in sys.argv[2:]]
    j = json.loads((JOBS / jid / "job.json").read_text("utf-8")); tr = json.loads((JOBS / jid / "transcript.json").read_text("utf-8"))
    video = JOBS / jid / "source.mp4"; cap = cv2.VideoCapture(str(video)); fw, fh = int(cap.get(3)), int(cap.get(4)); cap.release()
    for c in j["clips"]:
        if want and c["id"] not in want: continue
        p = speaker.plan(video, c["start"], c["end"], fw, fh, tr["words"], log=lambda m: None)
        a = p.get("analysis") or {}
        cuts = [f / speaker.FPS for f in (p.get("cuts") or a.get("cuts") or [])][1:]
        print(f"clip {c['id']} ({c['end'] - c['start']:.0f}s, {p.get('people')} people):", json.dumps(summary(p["segments"], cuts, c["end"] - c["start"])))
