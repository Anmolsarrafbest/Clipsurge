# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""'What is this video about?': talking points with exact moments, made by the connected AI model.
The transcript is read in parts (about 5 minutes each). For every part the model returns 1 to 3 talking points and the
transcript lines that show each one. Times come from those lines (never from the model's own numbers), are stretched to a
usable clip length and tidied to sentence edges. Results are saved per video and language, so asking again is instant."""
import json, re, threading, time
from . import analyze, llm
from .jobs import JOBS, load as load_job

_state = {}; _lock = threading.Lock()
MINLEN, MAXLEN = 15.0, 60.0
NAMES = {"en": "English", "ar": "Arabic"}

def lang_of(text):
    return "ar" if re.search(r"[\u0600-\u06FF]", text or "") else "en"

def _path(jid, lang): return JOBS / jid / f"outline_{lang}.json"
def _sig(jid):
    p = JOBS / jid / "transcript.json"
    return f"{p.stat().st_size}" if p.exists() else ""

def mmss(t):
    t = int(t); return f"{t // 60}:{t % 60:02d}" if t < 3600 else f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"

def _chunks(segs, max_words=900, max_secs=330):
    out, cur, w, t0 = [], [], 0, None
    for i, s in enumerate(segs):
        n = len(s["text"].split())
        if cur and (w + n > max_words or s["e"] - t0 > max_secs): out.append(cur); cur, w, t0 = [], 0, None
        if t0 is None: t0 = s["s"]
        cur.append(i); w += n
    if cur: out.append(cur)
    return out

def _ints(v):
    try: return int(str(v).strip().strip("[]# "))
    except Exception: return None

def _span(segs, a, b, words, duration, bnd=None):
    """Turn a range of transcript lines into clip times of a usable length, tidied to sentence edges."""
    a, b = max(0, min(a, b)), min(len(segs) - 1, max(a, b))
    while segs[b]["e"] - segs[a]["s"] < MINLEN and (b < len(segs) - 1 or a > 0):          # too short: take neighbouring lines
        if b < len(segs) - 1: b += 1
        if segs[b]["e"] - segs[a]["s"] >= MINLEN: break
        if a > 0: a -= 1
    while segs[b]["e"] - segs[a]["s"] > MAXLEN and b > a: b -= 1                           # too long: stop at the last line that fits
    s, e = segs[a]["s"], segs[b]["e"]
    if words:
        s, e, _ = analyze.snap_clip(s, e, words, segs, MINLEN, MAXLEN, duration, bnd)
    return round(max(0, s), 2), round(min(duration, e), 2)

def _dedupe(points):
    """Drop points that show (almost) the same stretch of the video as a more important one, then put them in time order."""
    keep = []
    for p in sorted(points, key=lambda p: (-p["importance"], p["start"])):
        L = max(1.0, p["end"] - p["start"])
        if all(max(0.0, min(p["end"], k["end"]) - max(p["start"], k["start"])) / min(L, max(1.0, k["end"] - k["start"])) < 0.4 for k in keep): keep.append(p)
    return sorted(keep, key=lambda p: p["start"])

def _run(jid, lang):
    key = (jid, lang); st = _state[key]
    try:
        if not llm.model_id("rating"): raise RuntimeError("No AI model is connected. Open Settings, AI and agents, and start a model.")
        job = load_job(jid); tr = analyze.load_transcript(JOBS / jid / "transcript.json")
        segs = [s for s in tr["segments"] if s["text"].strip()]
        if len(segs) < 3: raise RuntimeError("This video has too little speech to explain.")
        duration = float((job.get("info") or {}).get("duration") or segs[-1]["e"]); words = tr.get("words") or []
        parts = _chunks(segs); points = []; fails = 0
        has_punct = sum(1 for w in words if analyze._END.search(w["w"].strip())) > 0.01 * max(1, len(words))
        bnd = analyze._boundaries(words, []) if has_punct else analyze._boundaries(words, segs)
        sysmsg = ("You explain a video to someone who has not watched it. You get numbered transcript lines from one part of the video, "
                  "each as [number] (time) text. Pick the real talking points of this part: 1 to 3, fewer if it is small talk or filler. "
                  "For each give: title (at most 8 words), explain (one or two plain sentences saying what is said or what happens), "
                  "from and to (the transcript line numbers of the best 15 to 45 second stretch that shows it), importance (1 to 10, how central it is to the whole video). "
                  f"Write title and explain in {NAMES[lang]}. Only use what the lines say. Reply ONLY with JSON: "
                  '{"points":[{"title":"","explain":"","from":0,"to":0,"importance":5}]}')
        for pi, idx in enumerate(parts):
            st.update(pct=round(0.9 * pi / len(parts), 3), note=f"Reading part {pi + 1} of {len(parts)} ({mmss(segs[idx[0]]['s'])} to {mmss(segs[idx[-1]]['e'])})")
            lines = "\n".join(f"[{i}] ({mmss(segs[i]['s'])}) {segs[i]['text'][:320]}" for i in idx)
            res = llm.chat_json(sysmsg, lines, max_tokens=1600, role="rating")
            items = res.get("points") if isinstance(res, dict) else res
            if not isinstance(items, list): fails += 1; continue
            for it in items[:(1 if segs[idx[-1]]["e"] - segs[idx[0]]["s"] < 90 else 3)]:
                if not isinstance(it, dict) or not str(it.get("title", "")).strip(): continue
                a, b = _ints(it.get("from")), _ints(it.get("to"))
                if a is None or b is None or not (idx[0] <= a <= idx[-1]) or not (idx[0] <= b <= idx[-1]): a, b = idx[0], idx[min(len(idx) - 1, 3)]
                s, e = _span(segs, a, b, words, duration, bnd)
                imp = _ints(it.get("importance")) or 5
                points.append({"title": str(it["title"]).strip()[:90], "explain": str(it.get("explain", "")).strip()[:320], "start": s, "end": e,
                               "importance": max(1, min(10, imp)), "quote": segs[max(0, min(a, b))]["text"][:140]})
        if not points: raise RuntimeError("The AI model did not return usable talking points. Try again, or use a larger model.")
        points = _dedupe(points)
        for n, p in enumerate(points): p["id"] = n + 1
        for p in sorted(points, key=lambda p: (-p["importance"], p["start"]))[:8]: p["key"] = True
        st.update(pct=0.93, note="Writing the summary")
        brief = "\n".join(f"- {mmss(p['start'])} {p['title']}: {p['explain']}" for p in points[:70])
        sm = llm.chat_json(f"You explain a video to someone who has not watched it. From these talking points write what the whole video is about: 3 to 5 plain sentences, and a topic label of at most 6 words. Write in {NAMES[lang]}. Reply ONLY with JSON: " + '{"about":"","topic":""}',
                           brief, max_tokens=900, role="rating")
        about = (sm or {}).get("about") if isinstance(sm, dict) else None
        if not about: about = " ".join(p["explain"] for p in sorted(points, key=lambda p: -p["importance"])[:3])
        out = {"summary": str(about).strip(), "topic": str((sm or {}).get("topic", "")) if isinstance(sm, dict) else "", "points": points, "duration": duration,
               "video": job.get("video") or "source.mp4", "model": llm.model_id("rating"), "sig": _sig(jid), "parts_failed": fails, "made": int(time.time())}
        _path(jid, lang).write_text(json.dumps(out, ensure_ascii=False), "utf-8")
        st.update(state="done", pct=1.0, note="")
    except Exception as e:
        st.update(state="error", error=str(e)[:200] if isinstance(e, RuntimeError) else f"{type(e).__name__}: {str(e)[:160]}")

def status(jid, lang="en", start=True):
    lang = lang if lang in NAMES else "en"; load_job(jid)           # raises when the video does not exist
    f = _path(jid, lang)
    if f.exists():
        try:
            d = json.loads(f.read_text("utf-8"))
            if d.get("sig") == _sig(jid): return {"state": "done", **d}
        except Exception: pass
    key = (jid, lang)
    with _lock:
        st = _state.get(key)
        if st and st["state"] == "running": return dict(st)
        if st and st["state"] == "error" and not start: return dict(st)
        if not start: return {"state": "none"}
        st = _state[key] = {"state": "running", "pct": 0.0, "note": "Starting", "error": ""}
        threading.Thread(target=_run, args=(jid, lang), daemon=True, name="outline").start()
        return dict(st)

def redo(jid, lang="en"):
    _path(jid, lang).unlink(missing_ok=True); _state.pop((jid, lang), None); return status(jid, lang, True)

OUTLINEQ = re.compile(r"(what(?:'s| is| was)?\s+(?:this|the|that)\s+(?:video|stream|clip|episode|podcast|talk)\s+(?:about|on)|what(?:'s| is)\s+it\s+about|"
                      r"\b(?:summari[sz]e|summary|overview|gist|tl;?dr|talking points?|key points?|main points?|main ideas?|explain (?:this|the) (?:video|stream|podcast|talk)|"
                      r"break (?:it|this|the video) down|walk me through)\b|(?:show|give|list|what are)\s+(?:me\s+)?(?:the\s+)?(?:highlights|topics)|"
                      r"الفيديو.{0,12}(?:عن|ايه)|(?:ايه|إيه|ما)\s+(?:هو\s+)?الفيديو|عن ايه|ملخص|لخص|النقاط (?:الرئيسية|المهمة))", re.I)
OUTLINE_NOT = re.compile(r"\b(make|cut|add|create|render|rename|delete|remove|title|caption|tags?|upload|schedule)\b", re.I)
