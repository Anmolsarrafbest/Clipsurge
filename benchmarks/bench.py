# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Detection benchmark. Uses YouTube's "most replayed" curve as an outside measure of which moments people
actually watch most. Compares Clipsurge's picks with chance. No AI model is called, so runs are repeatable.

    python benchmarks/bench.py                 # all variants
    python benchmarks/bench.py --variants base,semantic
Setup (once): python benchmarks/bench.py --fetch     (downloads the replay curves; needs internet)
Videos come from your own finished jobs in data/jobs, listed in benchmarks/cases.json (built by --fetch)."""
import argparse, json, os, re, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import numpy as np
from clipsurge import analyze, learn
HEAT, CASES, CACHE = ROOT / "benchmarks/heat", ROOT / "benchmarks/cases.json", ROOT / "data/bench_cache"
COUNT, MINLEN, MAXLEN = 10, 15, 45
analyze._llm_rate = lambda *a, **k: {}          # no AI model: repeatable
learn.apply = lambda *a, **k: None              # no personal learning: same for everyone

def fetch():
    import yt_dlp
    cases = []
    for p in sorted((ROOT / "data/jobs").glob("*/job.json")):
        j = json.loads(p.read_text("utf-8")); m = re.search(r"v=([\w-]{11})", j.get("source") or "")
        d = p.parent
        if not m or j.get("state") != "done" or not (d / "transcript.json").exists() or not (d / "audio.wav").exists(): continue
        vid = m.group(1)
        if any(c["vid"] == vid for c in cases): continue
        if not (HEAT / f"{vid}.json").exists():
            with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "no_warnings": True}) as y:
                i = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
            if not i.get("heatmap"): continue
            HEAT.mkdir(parents=True, exist_ok=True)
            (HEAT / f"{vid}.json").write_text(json.dumps({"vid": vid, "title": i.get("title"), "duration": i.get("duration"), "heat": i["heatmap"]}), "utf-8")
        h = json.loads((HEAT / f"{vid}.json").read_text("utf-8"))
        tr = json.loads((d / "transcript.json").read_text("utf-8"))
        cases.append({"vid": vid, "job": d.name, "title": h["title"][:50], "lang": tr.get("language"), "mode": (j.get("settings") or {}).get("mode", "auto"), "minutes": round(h["duration"] / 60)})
    CASES.write_text(json.dumps(cases, indent=1, ensure_ascii=False), "utf-8"); print(len(cases), "cases saved"); return cases

def heat_curve(vid, n):
    """Replay value for every second of the video (0..1)."""
    h = json.loads((HEAT / f"{vid}.json").read_text("utf-8"))
    sec = np.zeros(n)
    for b in h["heat"]:
        sec[int(b["start_time"]): int(np.ceil(b["end_time"]))] = b["value"]
    return sec

def window_scores(sec, length):
    c = np.concatenate([[0], np.cumsum(sec)]); L = int(max(1, length))
    return (c[L:] - c[:-L]) / L

def evaluate(picks, sec):
    """Percentile of each pick among every same-length window of the video (chance = 0.5), and share in the top 25%."""
    pct, hit = [], []; skip = int(len(sec) * 0.03)                  # the opening seconds always spike
    for s, e in picks:
        ws = window_scores(sec, e - s)[skip:]
        if len(ws) < 10: continue
        v = ws[min(len(ws) - 1, max(0, int(s) - skip))]
        pct.append(float((ws < v).mean() + 0.5 * (ws == v).mean())); hit.append(float(v >= np.quantile(ws, 0.75)))
    # peak recall: does a pick cover the 5 strongest, well-separated replay peaks?
    s2 = sec.copy(); s2[:skip] = 0; peaks = []
    for _ in range(5):
        t = int(s2.argmax()); peaks.append(t); s2[max(0, t - 45): t + 45] = 0
    rec = float(np.mean([any(s - 5 <= t <= e + 5 for s, e in picks) for t in peaks]))
    return float(np.mean(pct)), float(np.mean(hit)), rec

def energy_of(case):
    CACHE.mkdir(parents=True, exist_ok=True); f = CACHE / f"{case['vid']}.npy"
    if f.exists(): return np.load(f)
    e = analyze.audio_energy(ROOT / "data/jobs" / case["job"] / "audio.wav"); np.save(f, e); return e

def run_variant(case, variant, rs):
    d = ROOT / "data/jobs" / case["job"]
    tr = analyze.load_transcript(d / "transcript.json"); en = energy_of(case); dur = len(en)
    if variant == "random":
        L = (MINLEN + MAXLEN) / 2; st = rs.uniform(0, dur - L, COUNT); return [(s, s + L) for s in st]
    if variant == "loudest":
        z = (en - en.mean()) / (en.std() + 1e-6); L = 30; c = np.convolve(z, np.ones(L) / L, "valid"); out = []
        for t in np.argsort(-c):
            if all(abs(t - s) > L for s, _ in out): out.append((float(t), float(t + L)))
            if len(out) >= COUNT: break
        return out
    name, _, w = variant.partition("@")          # "semantic@0.6" = meaning scoring at 60% weight
    opts = {"semantic": name == "semantic", **({"sem_weight": float(w)} if w else {})}
    if name == "nosnap": opts = {"semantic": False, "snap": False}
    if name == "snap": opts = {"semantic": False, "snap": True}
    if name in ("snd", "mot", "both"):                      # "snd@0.3" = sound events at 30% weight
        ww = float(w or 0.3); opts = {"semantic": False, "snap": False, **({"snd_weight": ww} if name in ("snd", "both") else {}), **({"mot_weight": ww} if name in ("mot", "both") else {})}
    ms = analyze.find_moments(None, tr, dur, case["mode"], COUNT, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=opts, sig=sig_of(case))
    return [(m["start"], m["end"]) for m in ms]

def spearman(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if a.std() == 0 or b.std() == 0: return 0.0
    return float(np.corrcoef(a.argsort().argsort(), b.argsort().argsort())[0, 1])

def sig_of(case, with_motion=True):
    """Sound events (and picture motion) for a benchmark video, cached."""
    from clipsurge import senses
    d = ROOT / "data/jobs" / case["job"]; CACHE.mkdir(parents=True, exist_ok=True); f = CACHE / f"sig_{case['vid']}.npz"
    if f.exists(): z = np.load(f); out = {k: z[k] for k in z.files}
    else:
        n = len(energy_of(case)); ev = senses.sounds(d / "audio.wav", n); out = {"sound": np.max([ev[k] for k in ev], axis=0), **{"s_" + k: v for k, v in ev.items()}}
        np.savez(f, **out)
    mf = CACHE / f"motion_{case['vid']}.npy"
    if with_motion:
        if not mf.exists(): np.save(mf, senses.motion(d / "source.mp4", len(energy_of(case)))[0])
        out["motion"] = np.load(mf)
    return out

def signals(cases):
    """How well does each signal, on its own, predict where people replay? Rank correlation over EVERY candidate moment.
    'raw' compares with the whole video. 'local' removes the opening-minutes bias: is this moment above its own surroundings?"""
    names = ["peak", "mean", "kw", "wps", "hook", "_si", "snd", "mot", "heur", "pos"]; R = {k: {n: [] for n in names} for k in ("raw", "local")}
    for c in cases:
        d = ROOT / "data/jobs" / c["job"]; tr = analyze.load_transcript(d / "transcript.json"); en = energy_of(c); sec = heat_curve(c["vid"], len(en))
        analyze.find_moments(None, tr, len(en), c["mode"], COUNT, MINLEN, MAXLEN, lambda *_: None, energy=en, opts={"semantic": True, "sem_weight": 0.0}, sig=sig_of(c))
        cs = list(analyze._LAST); skip = int(len(sec) * 0.03); yr, yl, keep = [], [], []
        nb = max(120, int(len(sec) * 0.08))
        for i, m in enumerate(cs):
            L = max(1, int(m["e"] - m["s"])); ws = window_scores(sec, L); t = int(m["s"])
            if t < skip or t >= len(ws): continue
            v = ws[t]; yr.append(float((ws[skip:] < v).mean()))
            lo, hi = max(skip, t - nb), min(len(ws), t + nb); yl.append(float(v - ws[lo:hi].mean())); keep.append(i)
        for n in names:
            x = [cs[i]["s"] for i in keep] if n == "pos" else [cs[i][n] for i in keep]
            R["raw"][n].append(spearman(x, yr)); R["local"][n].append(spearman(x, yl))
    print(f"{'signal':<10}{'raw corr':>10}{'±':>7}{'local corr':>12}{'±':>7}   (local = above its own surroundings)")
    for n in names:
        a, b = np.array(R["raw"][n]), np.array(R["local"][n]); se = lambda r: r.std(ddof=1) / np.sqrt(len(r))
        print(f"{n:<10}{a.mean():>10.3f}{se(a):>7.3f}{b.mean():>12.3f}{se(b):>7.3f}   local positive in {int((b > 0).sum())} of {len(b)}")

def edges(cases):
    """Do the picked clips start and end at natural points? (before vs after tidying)"""
    print(f"{'video':<34}{'start ok':>16}{'end ok':>16}   (share of clips; without -> with tidying)")
    tot = {"nosnap": [], "snap": []}
    for c in cases:
        tr = analyze.load_transcript(ROOT / "data/jobs" / c["job"] / "transcript.json"); row = []
        for v in ("nosnap", "snap"):
            pk = run_variant(c, v, None); r = analyze.clean_edges(pk, tr["words"], tr["segments"]); tot[v].append(r); row.append(r)
        print(f"{c['title'][:33]:<34}{row[0][0]:>7.0%} ->{row[1][0]:>4.0%}{row[0][1]:>8.0%} ->{row[1][1]:>4.0%}")
    a, b = np.array(tot["nosnap"]).mean(0), np.array(tot["snap"]).mean(0)
    print(f"{'AVERAGE':<34}{a[0]:>7.0%} ->{b[0]:>4.0%}{a[1]:>8.0%} ->{b[1]:>4.0%}")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--fetch", action="store_true"); ap.add_argument("--variants", default="random,loudest,base,semantic")
    ap.add_argument("--signals", action="store_true"); ap.add_argument("--edges", action="store_true"); ap.add_argument("--out", default=""); a = ap.parse_args()
    if a.fetch: fetch(); return
    cases = json.loads(CASES.read_text("utf-8"))
    if a.signals: signals(cases); return
    if a.edges: edges(cases); return
    vs = a.variants.split(","); res = {v: [] for v in vs}
    print(f"{'video':<34}{'lang':<5}{'min':>4}  " + "  ".join(f"{v[:9]:>9}" for v in vs) + "   (replay percentile, 0.50 = chance)")
    for c in cases:
        sec = heat_curve(c["vid"], len(energy_of(c))); row = []
        for v in vs:
            if v == "random":
                r = np.mean([evaluate(run_variant(c, v, np.random.RandomState(i)), sec) for i in range(40)], axis=0)
            else: r = np.array(evaluate(run_variant(c, v, None), sec))
            res[v].append(r.tolist()); row.append(r[0])
        print(f"{c['title'][:33]:<34}{c['lang']:<5}{c['minutes']:>4}  " + "  ".join(f"{x:>9.2f}" for x in row))
    print("-" * 80); summ = {}
    for v in vs:
        r = np.array(res[v]); summ[v] = {"percentile": round(r[:, 0].mean(), 3), "top25": round(r[:, 1].mean(), 3), "peak_recall": round(r[:, 2].mean(), 3), "se": round(r[:, 0].std(ddof=1) / np.sqrt(len(r)), 3)}
    print(f"{'AVERAGE':<44}" + "  ".join(f"{summ[v]['percentile']:>9.2f}" for v in vs))
    print(f"{'in top 25% of moments':<44}" + "  ".join(f"{summ[v]['top25']:>9.2f}" for v in vs))
    print(f"{'covers the 5 biggest replay peaks':<44}" + "  ".join(f"{summ[v]['peak_recall']:>9.2f}" for v in vs))
    base = np.array(res.get("base", [[0]] * len(cases)))[:, 0]
    for v in vs:
        if v in ("base", "random", "loudest") or "base" not in res: continue
        d = np.array(res[v])[:, 0] - base
        print(f"{v} vs base: {d.mean():+.3f} per video (±{d.std(ddof=1)/np.sqrt(len(d)):.3f}), better on {int((d > 0).sum())} of {len(d)} videos")
    if a.out: Path(a.out).write_text(json.dumps({"summary": summ, "cases": cases, "time": time.time()}, indent=1), "utf-8")

if __name__ == "__main__": main()
