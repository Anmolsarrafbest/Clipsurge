# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Side-by-side judging: for the same moment, is the widened clip better than the original? The AI model sees both versions
(random order) with the speech around them. Reports how often the new version wins among the clips that actually changed.
    python benchmarks/boundaries_pair.py new_variant [old_variant] [clips per video]"""
import hashlib, json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
import numpy as np
from bench import *
from boundaries import VARIANTS
from clipsurge import llm
CJ = ROOT / "data/bench_cache/judge_pair.json"; cache = json.loads(CJ.read_text("utf-8")) if CJ.exists() else {}
SYS = ("Two cuts, A and B, were taken from the same spot of a longer video. You see the speech BEFORE, then cut A, cut B, and the speech AFTER (all inside the same stretch). "
       "Which cut is the better short clip? Better means: a viewer who has not seen the video understands it on its own, it starts where the thought starts (not in the middle of a reply), "
       "and it ends when the point is finished (not on an unanswered question or half a sentence). Longer is NOT better: do not prefer a cut because it has more, "
       "and penalise a cut that drifts into a different topic. "
       'Reply ONLY with JSON: {"better":"A|B|same","why":"max 12 words"}')

def text_of(segs, s, e): return " ".join(x["text"] for x in segs if x["s"] >= s - 0.3 and x["e"] <= e + 0.3)

def pair(c, segs, old, new, rs):
    flip = rs.rand() < 0.5; a, b = (new, old) if flip else (old, new)
    k = hashlib.md5(f"{c['vid']}|{round(a[0])}-{round(a[1])}|{round(b[0])}-{round(b[1])}".encode()).hexdigest()
    lo = min(a[0], b[0]); hi = max(a[1], b[1])
    if k not in cache:
        bef = " ".join(x["text"] for x in segs if lo - 45 <= x["s"] and x["e"] <= lo + 0.3); aft = " ".join(x["text"] for x in segs if hi - 0.3 <= x["s"] <= hi + 45)
        r = llm.chat_json(SYS, f"BEFORE: {bef[-700:]}\n[CUT A]: {text_of(segs, *a)[:1500]}\n[CUT B]: {text_of(segs, *b)[:1500]}\nAFTER: {aft[:700]}", max_tokens=300, role="rating")
        if not (isinstance(r, dict) and r.get("better") in ("A", "B", "same")): return None
        cache[k] = r["better"]; CJ.write_text(json.dumps(cache), "utf-8")
    v = cache[k]
    return "same" if v == "same" else ("new" if (v == "A") == flip else "old")

def main():
    new = sys.argv[1]; old = sys.argv[2] if len(sys.argv) > 2 else "snap"; per = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    cases = json.loads(CASES.read_text("utf-8")); res = []; lens = []; unchanged = total = 0; rs = np.random.RandomState(5)
    print("model:", llm.model_id("rating"), "|", new, "vs", old, flush=True)
    for c in cases:
        tr = analyze.load_transcript(ROOT / "data/jobs" / c["job"] / "transcript.json"); en = energy_of(c); segs = tr["segments"]
        O = analyze.find_moments(None, tr, len(en), c["mode"], per, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS[old])
        N = analyze.find_moments(None, tr, len(en), c["mode"], per, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS[new]); t0 = time.time(); k = 0
        for n in N:
            best = max(O, key=lambda o: max(0, min(o["end"], n["end"]) - max(o["start"], n["start"])), default=None)
            if not best or max(0, min(best["end"], n["end"]) - max(best["start"], n["start"])) < 0.5 * min(best["end"] - best["start"], n["end"] - n["start"]): continue
            total += 1
            if abs(best["start"] - n["start"]) < 0.5 and abs(best["end"] - n["end"]) < 0.5: unchanged += 1; continue
            r = pair(c, segs, (best["start"], best["end"]), (n["start"], n["end"]), rs)
            if r: res.append(r); lens.append((best["end"] - best["start"], n["end"] - n["start"]))
        print(f"{c['title'][:34]:<36}{time.time() - t0:>4.0f}s", flush=True)
    w, l, s = res.count("new"), res.count("old"), res.count("same")
    print(f"\n{new} vs {old}: {total} matched clips, {unchanged} unchanged, {len(res)} judged")
    print(f"new version better {w} ({w / max(1, len(res)):.0%}), old better {l} ({l / max(1, len(res)):.0%}), same {s}")
    if lens: a = np.array(lens); print(f"average length old {a[:, 0].mean():.0f}s -> new {a[:, 1].mean():.0f}s")

if __name__ == "__main__": main()
