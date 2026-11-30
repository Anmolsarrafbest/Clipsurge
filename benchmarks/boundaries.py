# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Do the picked clips cover their whole point? An AI model (the one connected in Clipsurge) judges each clip using the speech
60 s before and after it. Same clips are judged for every variant, ratings are cached.
    python benchmarks/boundaries.py [variants] [clips per video]      variants: none,snap,cues,cues+sim"""
import hashlib, json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
import numpy as np
from bench import *
from clipsurge import llm
VARIANTS = {"none": {"complete": False, "snap": False, "ai_edges": False}, "snap": {"complete": False, "snap": True, "ai_edges": False},
            "cues": {"complete": True, "similar": False, "snap": True, "ai_edges": False}, "cues+sim": {"complete": True, "similar": True, "snap": True, "ai_edges": False},
            "ai": {"complete": True, "similar": False, "snap": True, "ai_edges": True}, "ai-only": {"complete": False, "snap": True, "ai_edges": True}}
CJ = ROOT / "data/bench_cache/judge.json"; cache = json.loads(CJ.read_text("utf-8")) if CJ.exists() else {}
SYS = ("You judge short video clips cut out of a longer video. You see the speech BEFORE the clip, the CLIP between the markers, and the speech AFTER it. "
       "Decide: (1) start: 'too_late' if the clip begins in the middle of a thought and the sentence or two just before is needed to understand it (a question being answered, a setup, who or what 'it' is), else 'ok'. "
       "(2) end: 'too_early' if the point is not finished when the clip stops (an unanswered question, a sentence cut short, the punchline or conclusion comes right after), else 'ok'. "
       "(3) understandable: 1 to 5, could someone who has not seen the video follow this clip on its own (5 = fully). "
       'Reply ONLY with JSON: {"start":"ok|too_late","end":"ok|too_early","understandable":1-5}')

def judge(c, segs, s, e):
    k = hashlib.md5(f"{c['vid']}|{round(s)}|{round(e)}".encode()).hexdigest()
    if k in cache: return cache[k]
    bef = " ".join(x["text"] for x in segs if s - 60 <= x["s"] and x["e"] <= s + 0.3); inn = " ".join(x["text"] for x in segs if x["s"] >= s - 0.3 and x["e"] <= e + 0.3)
    aft = " ".join(x["text"] for x in segs if e - 0.3 <= x["s"] <= e + 60)
    r = llm.chat_json(SYS, f"BEFORE: {bef[-900:]}\n<<<CLIP START>>>\n{inn[:1800]}\n<<<CLIP END>>>\nAFTER: {aft[:900]}", max_tokens=400, role="rating")
    if isinstance(r, dict) and r.get("start") in ("ok", "too_late") and r.get("end") in ("ok", "too_early"):
        try: r["understandable"] = float(r["understandable"])
        except Exception: r["understandable"] = None
        cache[k] = r; CJ.write_text(json.dumps(cache), "utf-8"); return r
    return None

def main():
    vs = (sys.argv[1] if len(sys.argv) > 1 else "snap,cues,cues+sim").split(","); per = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    cases = json.loads(CASES.read_text("utf-8")); R = {v: [] for v in vs}; L = {v: [] for v in vs}
    print("model:", llm.model_id("rating"), flush=True)
    for c in cases:
        tr = analyze.load_transcript(ROOT / "data/jobs" / c["job"] / "transcript.json"); en = energy_of(c); t0 = time.time()
        for v in vs:
            ms = analyze.find_moments(None, tr, len(en), c["mode"], per, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS[v])
            for m in ms:
                r = judge(c, tr["segments"], m["start"], m["end"])
                if r: R[v].append(r); L[v].append(m["end"] - m["start"])
        print(f"{c['title'][:34]:<36}{time.time() - t0:>4.0f}s", flush=True)
    print(f"\n{'variant':<10}{'clips':>6}{'start ok':>10}{'end ok':>9}{'both ok':>9}{'understandable':>16}{'avg length':>12}")
    for v in vs:
        r = R[v]; n = len(r)
        if not n: continue
        so = np.mean([x["start"] == "ok" for x in r]); eo = np.mean([x["end"] == "ok" for x in r]); bo = np.mean([x["start"] == "ok" and x["end"] == "ok" for x in r])
        u = [x["understandable"] for x in r if x.get("understandable")]
        print(f"{v:<10}{n:>6}{so:>10.0%}{eo:>9.0%}{bo:>9.0%}{np.mean(u):>16.2f}{np.mean(L[v]):>11.0f}s")

if __name__ == "__main__": main()
