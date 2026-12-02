# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Fair test of clip STARTS. The old pair test let the judge see whole clips, and the new clips were about 7 s longer,
which can bias it. Here the judge sees only the first N words of each version, the same number of words for both,
so length cannot matter. Two tests:
  1. each opening alone: "can a new viewer follow this without what came before?" (yes/no, no comparison)
  2. the two openings side by side in random order: "which is the better place to start?"
    python benchmarks/starts_fair.py new_variant [old_variant] [clips per video] [words]"""
import hashlib, json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "benchmarks"))
import numpy as np
from bench import *
from boundaries import VARIANTS
from clipsurge import llm
CJ = ROOT / "data/bench_cache/judge_starts.json"; cache = json.loads(CJ.read_text("utf-8")) if CJ.exists() else {}
SOLO = ("You see the first words of a short video clip cut out of a longer video. Nothing before it is shown to the viewer. "
        "Can a viewer who has not seen the longer video follow this opening? Answer 'no' if it starts in the middle of a sentence, "
        "answers a question we did not hear, or refers to someone or something not introduced ('he', 'that', 'it', 'so then') in a way that leaves the viewer lost. "
        'Reply ONLY with JSON: {"standalone":"yes|no"}')
PAIR = ("Two possible openings, A and B, for the same short video clip. Each shows the first words only, the same number of words. "
        "Which is the better place for the clip to START, so a new viewer can follow it? Reply ONLY with JSON: {\"better\":\"A|B|same\"}")

def words_from(words, s, n):
    return " ".join(str(w["w"]).strip() for w in words if w["s"] >= s - 0.05 and str(w["w"]).strip())[:2000].split()[:n]

def ask(key, sysmsg, user):
    if key not in cache:
        r = llm.chat_json(sysmsg, user, max_tokens=120, role="rating")
        if not isinstance(r, dict): return None
        cache[key] = r; CJ.write_text(json.dumps(cache), "utf-8")
    return cache[key]

def main():
    new = sys.argv[1]; old = sys.argv[2] if len(sys.argv) > 2 else "snap"; per = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    N_W = int(sys.argv[4]) if len(sys.argv) > 4 else 14
    cases = json.loads(CASES.read_text("utf-8")); rs = np.random.RandomState(7)
    solo = {"old": [], "new": []}; pair = []; moved = []; total = same_start = 0
    print("model:", llm.model_id("rating"), "|", new, "vs", old, "| first", N_W, "words", flush=True)
    for c in cases:
        tr = analyze.load_transcript(ROOT / "data/jobs" / c["job"] / "transcript.json"); en = energy_of(c); W = tr["words"]
        O = analyze.find_moments(None, tr, len(en), c["mode"], per, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS[old])
        Nn = analyze.find_moments(None, tr, len(en), c["mode"], per, MINLEN, MAXLEN, lambda *_: None, energy=en, opts=VARIANTS[new]); t0 = time.time()
        for n in Nn:
            best = max(O, key=lambda o: max(0, min(o["end"], n["end"]) - max(o["start"], n["start"])), default=None)
            if not best or max(0, min(best["end"], n["end"]) - max(best["start"], n["start"])) < 0.5 * min(best["end"] - best["start"], n["end"] - n["start"]): continue
            total += 1
            if abs(best["start"] - n["start"]) < 1.0: same_start += 1; continue
            a, b = words_from(W, best["start"], N_W), words_from(W, n["start"], N_W)
            if len(a) < N_W or len(b) < N_W or a == b: continue
            moved.append(best["start"] - n["start"])
            for lab, ws in (("old", a), ("new", b)):
                r = ask("solo|" + hashlib.md5(" ".join(ws).encode()).hexdigest(), SOLO, " ".join(ws))
                if r and r.get("standalone") in ("yes", "no"): solo[lab].append(r["standalone"] == "yes")
            flip = rs.rand() < 0.5; A, B = (b, a) if flip else (a, b)
            r = ask("pair|" + hashlib.md5((" ".join(A) + "||" + " ".join(B)).encode()).hexdigest(), PAIR, f"A: {' '.join(A)}\nB: {' '.join(B)}")
            if r and r.get("better") in ("A", "B", "same"):
                pair.append("same" if r["better"] == "same" else ("new" if (r["better"] == "A") == flip else "old"))
        print(f"{c['title'][:34]:<36}{time.time() - t0:>4.0f}s", flush=True)
    print(f"\n{new} vs {old}: {total} matched clips, {same_start} with the same start, {len(moved)} judged")
    if moved: print(f"new start is on average {np.mean(moved):.1f} s earlier (median {np.median(moved):.1f} s)")
    for lab in ("old", "new"):
        v = solo[lab]; print(f"opening understandable on its own, {lab}: {sum(v)}/{len(v)} = {sum(v) / max(1, len(v)):.0%}")
    w, l, s = pair.count("new"), pair.count("old"), pair.count("same")
    print(f"side by side: new better {w}, old better {l}, same {s}")
    if w + l:
        from math import comb
        k, n_ = max(w, l), w + l; p = 2 * sum(comb(n_, i) for i in range(k, n_ + 1)) / 2 ** n_
        print(f"sign test p = {min(1.0, p):.3f} (below 0.05 = unlikely to be chance)")
    a, b = solo["old"], solo["new"]
    if a and b:     # paired: same clips
        k_ = min(len(a), len(b)); gain = sum(1 for x, y in zip(a[:k_], b[:k_]) if y and not x); loss = sum(1 for x, y in zip(a[:k_], b[:k_]) if x and not y)
        from math import comb
        n_ = gain + loss; p = 2 * sum(comb(n_, i) for i in range(max(gain, loss), n_ + 1)) / 2 ** n_ if n_ else 1.0
        print(f"per clip: fixed by the new start {gain}, broken by it {loss}, sign test p = {min(1.0, p):.3f}")

if __name__ == "__main__": main()
