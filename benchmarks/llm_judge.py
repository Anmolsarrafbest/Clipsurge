# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Does the connected AI model, used as a judge, predict where people replay? (same measure as bench.py --signals)
Rates a repeatable random sample of moments per video, then compares its ratings with the replay curve."""
import json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
import numpy as np
from bench import *            # also switches off AI rating inside find_moments and personal learning
from clipsurge import llm
N, BATCH = int(sys.argv[1]) if len(sys.argv) > 1 else 48, 12
SYS = ("You pick viral short-video moments. For each candidate rate 0-100 how well it works as a standalone short "
       "(hook, emotion, surprise, clear payoff). Be strict: most moments are ordinary and should score under 40. "
       'Reply ONLY with a JSON array: [{"id":0,"score":0-100}]')
print("model:", llm.model_id("rating"), flush=True)
cases = json.loads(CASES.read_text("utf-8")); R = {"llm": [], "heur": [], "loud": []}; used = 0
for c in cases:
    d = ROOT / "data/jobs" / c["job"]; tr = analyze.load_transcript(d / "transcript.json"); en = energy_of(c); sec = heat_curve(c["vid"], len(en))
    analyze.find_moments(None, tr, len(en), c["mode"], COUNT, MINLEN, MAXLEN, lambda *_: None, energy=en, opts={"semantic": False})
    cs = list(analyze._LAST); skip = int(len(sec) * 0.03); nb = max(120, int(len(sec) * 0.08)); ok = []
    for m in cs:
        L = max(1, int(m["e"] - m["s"])); ws = window_scores(sec, L); t = int(m["s"])
        if t < skip or t >= len(ws) or len(m["text"].split()) < 8: continue
        lo, hi = max(skip, t - nb), min(len(ws), t + nb); ok.append((m, float(ws[t] - ws[lo:hi].mean())))
    rs = np.random.RandomState(11); pick = [ok[i] for i in rs.choice(len(ok), min(N, len(ok)), replace=False)]
    cache = ROOT / f"data/bench_cache/llm_{c['vid']}.json"; scores = json.loads(cache.read_text("utf-8")) if cache.exists() else {}
    t0 = time.time()
    for b in range(0, len(pick), BATCH):
        chunk = pick[b:b + BATCH]
        if all(str(int(m["s"])) in scores for m, _ in chunk): continue
        items = [{"id": i, "text": m["text"][:500]} for i, (m, _) in enumerate(chunk)]
        res = llm.chat_json(SYS, f"Video type: {c['mode']}\nCandidates:\n{json.dumps(items, ensure_ascii=False)}", role="rating")
        if isinstance(res, list):
            for r in res:
                try: scores[str(int(chunk[int(r['id'])][0]['s']))] = float(r["score"])
                except Exception: pass
    cache.write_text(json.dumps(scores), "utf-8")
    pairs = [(scores[str(int(m["s"]))], m["heur"], m["peak"], y) for m, y in pick if str(int(m["s"])) in scores]
    if len(pairs) < 10: print(c["title"][:30], "too few ratings", len(pairs), flush=True); continue
    a = np.array(pairs); used += 1
    for k, col in (("llm", 0), ("heur", 1), ("loud", 2)): R[k].append(spearman(a[:, col], a[:, 3]))
    print(f"{c['title'][:32]:<34}{len(pairs):>3} rated in {time.time()-t0:>3.0f}s   AI {R['llm'][-1]:+.2f}   old score {R['heur'][-1]:+.2f}   loudness {R['loud'][-1]:+.2f}", flush=True)
for k, n in (("llm", "AI model as judge"), ("heur", "old scoring"), ("loud", "loudness peak")):
    r = np.array(R[k]); print(f"{n:<20} avg corr with replay peaks {r.mean():+.3f} ± {r.std(ddof=1)/np.sqrt(len(r)):.3f}   positive in {int((r > 0).sum())} of {len(r)}")
