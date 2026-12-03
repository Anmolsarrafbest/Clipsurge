# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Check an interface translation against the Spanish file (the reference key set).
    python benchmarks/i18n_check.py web/i18n/ar.json
Fails when a string is missing, untranslated where it should not be, or a {0} placeholder is lost or added."""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PH = re.compile(r"\{\d\}")

def check(path):
    ref = json.loads((ROOT / "web/i18n/es.json").read_text("utf-8")); d = json.loads(Path(path).read_text("utf-8"))
    errs = []
    for k in ("lang", "name", "exact", "patterns"):
        if k not in d: errs.append(f"missing top-level '{k}'")
    ex = d.get("exact", {}); miss = [k for k in ref["exact"] if k not in ex]
    extra = [k for k in ex if k not in ref["exact"]]
    if miss: errs.append(f"{len(miss)} exact strings missing, e.g. {miss[:3]}")
    if extra: errs.append(f"{len(extra)} exact keys not in the reference (changed English?), e.g. {extra[:3]}")
    for k, v in ex.items():
        if not isinstance(v, str) or not v.strip(): errs.append(f"empty: {k[:60]}")
        elif sorted(PH.findall(k)) != sorted(PH.findall(v)): errs.append(f"placeholders differ: {k[:60]} -> {v[:60]}")
    pats = {p[0]: p for p in d.get("patterns", [])}
    pm = [p[0] for p in ref["patterns"] if p[0] not in pats]
    if pm: errs.append(f"{len(pm)} patterns missing, e.g. {pm[:3]}")
    for a, p in pats.items():
        if sorted(PH.findall(a)) != sorted(PH.findall(p[1])): errs.append(f"pattern placeholders differ: {a[:60]} -> {p[1][:60]}")
        if len(re.sub(r"[^A-Za-z]", "", PH.sub("", a))) < 6 and not (len(p) > 2 and p[2]):   # i18n.js skips these unless flagged
            errs.append(f"short pattern needs the third element 1 or it is ignored: {a}")
    same = sum(1 for k, v in ex.items() if v == k and re.search(r"[A-Za-z]{4}", k))
    if d.get("lang") in ("ar", "hi") and same > 0.15 * len(ex): errs.append(f"{same} strings left in English")
    return errs

if __name__ == "__main__":
    bad = 0
    for p in sys.argv[1:]:
        e = check(p); bad += bool(e)
        print(p, "OK" if not e else f"{len(e)} problems"); [print("  ", x) for x in e[:15]]
    sys.exit(1 if bad else 0)
