# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Tools: results of posted clips, cross-post kits, and trend matching over your own videos (experimental)."""
import re, shutil, statistics, time, calendar
from . import jobs, insights
from .config import DATA, JOBS

# ------------------------------------------------------------------ results of posted clips
def _age_days(pub):
    try: return max(1.0, (time.time() - calendar.timegm(time.strptime(pub[:19], "%Y-%m-%dT%H:%M:%S"))) / 86400)
    except Exception: return None

def results():
    db = insights._load().get("videos", {}); rows = []
    for v, t in insights.tracked().items():
        st = db.get(v) or {}; m = t.get("meta") or {}; age = _age_days(st.get("published") or "")
        if st.get("views") is None: continue
        rows.append({"id": v, "url": t.get("url"), "title": t.get("title") or "", "jid": t["jid"], "cid": t["cid"], "views": st["views"], "likes": st.get("likes", 0), "comments": st.get("comments", 0),
                     "privacy": st.get("privacy"), "published": st.get("published"), "age": round(age, 1) if age else None, "vpd": round(st["views"] / age, 2) if age else None,
                     "dur": m.get("dur"), "score": m.get("score"), "mode": m.get("mode"), "layout": m.get("layout"), "narration": bool(m.get("narration"))})
    ok = [r for r in rows if r["age"] and r["age"] >= 3 and r["privacy"] in ("public", "unlisted")]
    base = statistics.median([r["vpd"] for r in ok]) if len(ok) >= 5 else None
    for r in rows: r["ratio"] = round(r["vpd"] / base, 2) if (base and r["vpd"] is not None and r in ok) else None
    rows.sort(key=lambda r: r["published"] or "", reverse=True)
    return {"rows": rows, "n_ok": len(ok), "median_vpd": round(base, 2) if base else None, "total_views": sum(r["views"] for r in rows), "findings": findings(ok)}

def findings(ok):
    """What the better half of your clips has in common. Needs 8 clips old enough to judge, and says so when it does not have them."""
    ranked = [r for r in ok if r["ratio"] is not None]
    if len(ranked) < 8: return {"enough": False, "need": 8, "have": len(ranked), "lines": []}
    ranked.sort(key=lambda r: -r["ratio"]); h = len(ranked) // 2; top, rest = ranked[:h], ranked[-h:]; out = []
    for key, label, unit in (("dur", "length", " s"), ("score", "Clipsurge score", "")):
        a = [r[key] for r in top if r.get(key) is not None]; b = [r[key] for r in rest if r.get(key) is not None]
        if len(a) >= 3 and len(b) >= 3:
            x, y = statistics.median(a), statistics.median(b)
            if y and abs(x - y) / y >= 0.2: out.append(f"Your better half has a {label} of {x:.0f}{unit} (median) against {y:.0f}{unit} for the rest.")
    for key, label in (("narration", "narration"),):
        a, b = sum(1 for r in top if r.get(key)) / len(top), sum(1 for r in rest if r.get(key)) / len(rest)
        if abs(a - b) >= 0.25: out.append(f"{a:.0%} of the better half use {label}, against {b:.0%} of the rest.")
    for key, label in (("layout", "layout"), ("mode", "video type")):
        ca = {}; 
        for r in top: ca[r.get(key)] = ca.get(r.get(key), 0) + 1
        cb = {}
        for r in rest: cb[r.get(key)] = cb.get(r.get(key), 0) + 1
        for k, n in ca.items():
            if k and n >= 3 and n / len(top) - cb.get(k, 0) / len(rest) >= 0.3: out.append(f"The {label} \"{k}\" is much more common in your better half ({n} of {len(top)}) than in the rest ({cb.get(k, 0)} of {len(rest)}).")
    if not out: out.append("Nothing stands out: the better and the worse half look alike on length, score, layout and narration.")
    return {"enough": True, "lines": out, "n": len(ranked), "caveat": "With this few clips this can easily be chance. Treat it as a hint, and look again when you have more."}

# ------------------------------------------------------------------ cross-post kit
def _slug(t): return re.sub(r"[^\w\- ]+", "", t or "clip").strip().replace(" ", "-")[:40] or "clip"

def _tags(j, c):
    tags = [re.sub(r"[^\w]", "", str(t)).lower() for t in (c.get("tags") or [])]
    if len(tags) < 5:
        try:
            tr = insights.trending(insights.topic_for(j, c), wait=False)
            tags += [re.sub(r"[^\w]", "", (t["tag"] if isinstance(t, dict) else str(t))).lower() for t in (tr.get("tags") or [])]
        except Exception: pass
    out = []
    for t in tags:
        if t and t not in out: out.append(t)
    return out[:8]

def build(jid, cids):
    j = jobs.load(jid); stamp = time.strftime("%Y%m%d-%H%M%S"); root = DATA / "exports" / stamp; root.mkdir(parents=True, exist_ok=True); done = []
    best = ""
    try:
        from . import competitors
        bt = (competitors._load().get("learned") or {}).get("best_times") or []
        best = ", ".join(f"{b['day']} {b['from']:02d}:00 to {b['to']:02d}:00" for b in bt[:3])
    except Exception: pass
    for n, cid in enumerate(cids, 1):
        c = next((x for x in j["clips"] if x["id"] == cid), None)
        if not c or not c.get("file") or not (JOBS / jid / c["file"]).exists(): continue
        title = (c.get("title") or f"Clip {cid}").strip(); tags = _tags(j, c); d = root / f"{n:02d}-{_slug(title)}"; d.mkdir()
        shutil.copy2(JOBS / jid / c["file"], d / "video.mp4"); files = ["video.mp4"]
        for ext, name in (("jpg", "cover.jpg"), ("srt", "captions.srt")):
            f = (JOBS / jid / c["file"]).with_suffix("." + ext)
            if f.exists(): shutil.copy2(f, d / name); files.append(name)
        ht = lambda k: " ".join("#" + t for t in tags[:k])
        txt = (f"TIKTOK (caption, keep it short)\n{title[:90]} {ht(4)}\n\nINSTAGRAM REELS\n{title}\n\n{ht(5)}\n\n"
               f"YOUTUBE SHORTS\nTitle: {title[:90]} #Shorts\nTags: {', '.join(tags)}\n\n"
               + (f"POSTING TIMES that did well for similar channels (your time zone): {best}\n\n" if best else "")
               + "Check each platform's current rules and add the platform's own sound or labels if you need them. You stay responsible for what you post.\n")
        try:                                   # reshared clip: the credit goes with every platform's text
            from . import reshare
            cr = reshare.with_credit(jid, "")
            if cr: txt = f"CREDIT (keep this in every post)\n{cr}\n\n" + txt
        except Exception: pass
        (d / "captions.txt").write_text(txt, "utf-8"); files.append("captions.txt"); done.append({"title": title, "folder": d.name, "files": files})
    return {"folder": str(root), "clips": done}

# ------------------------------------------------------------------ trend match
def trend_words():
    """Starting words for the box: what worked for competitors plus tags trending on your topic."""
    words = []; src = []
    try:
        from . import competitors
        d = competitors._load(); kw = ((d.get("learned") or {}).get("hints") or {}).get("keywords") or []
        words += kw; src.append("competitors" if kw else "")
        q = (d.get("queries") or [""])[0]
        if q:
            tr = insights.trending(q, wait=False); tg = [t["tag"] if isinstance(t, dict) else str(t) for t in (tr.get("tags") or [])[:8]]
            words += [re.sub(r"[^\w ]", "", t).lower() for t in tg]; src.append("trending" if tg else "")
    except Exception: pass
    out = []
    for w in words:
        if w and w not in out: out.append(w)
    return {"words": out[:14], "from": [s for s in src if s]}

def trend_match(words, limit=20, max_jobs=60):
    """Windows of 20 to 45 seconds in your finished videos that talk about the given words, best first."""
    from . import analyze
    terms = [w.strip().lower() for w in words if w and w.strip()][:20]
    if not terms: return {"hits": [], "searched": 0}
    hits = []; searched = 0
    for jb in jobs.list_jobs()[:max_jobs]:
        if jb.get("state") != "done": continue
        try: tr = analyze.load_transcript(JOBS / jb["id"] / "transcript.json")
        except Exception: continue
        segs = [s for s in tr.get("segments", []) if s["text"].strip()]
        if not segs: continue
        searched += 1; have = [(c["start"], c["end"]) for c in jb.get("clips", [])]; found = []
        i = 0
        while i < len(segs):
            j = i; text = ""
            while j < len(segs) and segs[j]["e"] - segs[i]["s"] < 30: text += " " + segs[j]["text"]; j += 1
            low = text.lower(); got = [t for t in terms if t in low]
            if got:
                s, e = segs[i]["s"], segs[min(j, len(segs) - 1)]["e"]
                if all(min(e, b) - max(s, a) < 0.5 * (e - s) for a, b in have): found.append({"job": jb["id"], "title": jb.get("title") or jb["id"], "project": jb.get("project"), "start": round(s, 1), "end": round(min(e, s + 45), 1),
                                                                                              "text": text.strip()[:260], "terms": got, "score": len(got) * 10 + sum(low.count(t) for t in got)})
            i = max(i + 1, j - 1) if got else i + 1
        found.sort(key=lambda h: -h["score"]); taken = []
        for h in found:                                           # at most 3 per video and no overlaps
            if len([t for t in taken]) >= 3: break
            if all(min(h["end"], t["end"]) - max(h["start"], t["start"]) <= 0 for t in taken): taken.append(h)
        hits += taken
    hits.sort(key=lambda h: -h["score"])
    need = 2 if len(terms) >= 3 else 1
    return {"hits": [h for h in hits if len(h["terms"]) >= need][:limit], "searched": searched}
