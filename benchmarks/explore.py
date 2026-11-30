# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Can ANY model predict replay peaks from the candidate numbers or the meaning vectors?
Trains on 6 videos, tests on the 7th (leave-one-video-out), so it cannot memorise."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
import numpy as np
import bench; from bench import *
from clipsurge import semantic
cases = json.loads(CASES.read_text("utf-8")); D = []
for c in cases:
    d = ROOT / "data/jobs" / c["job"]; tr = analyze.load_transcript(d / "transcript.json"); en = energy_of(c); sec = heat_curve(c["vid"], len(en))
    analyze.find_moments(None, tr, len(en), c["mode"], COUNT, MINLEN, MAXLEN, lambda *_: None, energy=en, opts={"semantic": True, "sem_weight": 0.0})
    cs = list(analyze._LAST); skip = int(len(sec) * 0.03); nb = max(120, int(len(sec) * 0.08)); rows = []
    for m in cs:
        L = max(1, int(m["e"] - m["s"])); ws = window_scores(sec, L); t = int(m["s"])
        if t < skip or t >= len(ws): continue
        lo, hi = max(skip, t - nb), min(len(ws), t + nb); rows.append((m, float(ws[t] - ws[lo:hi].mean())))
    ms = [r[0] for r in rows]; y = np.array([r[1] for r in rows]); y = y.argsort().argsort() / max(1, len(y) - 1)
    num = np.array([[m["peak"], m["mean"], m["kw"], m["wps"], m["hook"], m["_si"], m["len"], m["ext"]] for m in ms])
    num = (num - num.mean(0)) / (num.std(0) + 1e-6)
    emb = semantic.embed([m["text"] for m in ms]); D.append({"y": y, "num": num, "emb": emb, "title": c["title"], "lang": c["lang"]})
    print("prepared", c["title"][:30], len(y), flush=True)
def ridge(X, y, lam):
    A = X.T @ X + lam * np.eye(X.shape[1]); return np.linalg.solve(A, X.T @ (y - y.mean()))
for name, key, lams in (("numbers", "num", [10, 100, 1000]), ("meaning vectors", "emb", [1, 10, 100]), ("both", None, [10, 100])):
    for lam in lams:
        cors = []
        for k in range(len(D)):
            f = lambda d: d["num"] if key == "num" else d["emb"] if key == "emb" else np.hstack([d["num"], d["emb"]])
            Xtr = np.vstack([f(d) for i, d in enumerate(D) if i != k]); ytr = np.concatenate([d["y"] for i, d in enumerate(D) if i != k])
            w = ridge(Xtr, ytr, lam); cors.append(spearman(f(D[k]) @ w, D[k]["y"]))
        cors = np.array(cors); print(f"{name:<16} lam {lam:<5} held-out corr {cors.mean():+.3f} ± {cors.std(ddof=1)/np.sqrt(len(cors)):.3f}   per video {np.round(cors, 2).tolist()}")
