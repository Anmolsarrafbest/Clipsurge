# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Show what the goal matching picks on your real videos (no AI model, repeatable)."""
import json, os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import numpy as np
from clipsurge import analyze
analyze._llm_rate = lambda *a, **k: {}; analyze.learn.apply = lambda *a, **k: None

def job_dir(suffix): return ROOT / "data/jobs" / next(p for p in os.listdir(ROOT / "data/jobs") if p.endswith(suffix))
def run(suffix, goal, semantic):
    d = job_dir(suffix); tr = analyze.load_transcript(d / "transcript.json")
    vid = json.loads((d / "job.json").read_text("utf-8"))["source"][-11:]; en = np.load(ROOT / f"data/bench_cache/{vid}.npy")
    return analyze.find_moments(None, tr, len(en), "auto", 3, 15, 45, lambda *_: None, energy=en, brief={"ideas": [goal]}, opts={"semantic": semantic})

for suffix, goal in (("f1c8", "someone telling a funny story about their childhood"), ("c8f0", "talent is not the same as success")):
    for sem in (False, True):
        print(f"--- {suffix} goal: {goal!r}  meaning matching {'ON' if sem else 'OFF (old word matching)'}")
        for m in run(suffix, goal, sem): print(f"  {int(m['start']):>5}s score {m['score']:>3}  {m['text'][:105]}")
