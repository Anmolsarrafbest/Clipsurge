# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Title lab (experimental). Suggests titles, a description and hashtags for one clip. It combines what the clip actually says, your
own best-performing titles, what worked for the channels you track and the tags that are trending now. The connected AI model writes
the options; Clipsurge then checks each one against the clip's words and against the patterns it measured."""
import re, statistics
from . import jobs, llm, insights

def _words(t): return {w for w in re.findall(r"[^\W\d_]{3,}", (t or "").lower())}

def _clean(t): return re.sub(r"\s*#shorts\b", "", re.sub(r"\s+", " ", t or ""), flags=re.I).strip()

def context(j, c):
    """Everything known that can help, each piece marked with where it came from."""
    ctx = {"own": [], "theirs": [], "advice": [], "keywords": [], "openings": [], "tags": []}
    try:
        from . import competitors
        d = competitors._load(); own = [v for v in (d.get("own") or {}).get("videos", []) if v.get("ratio") is not None]
        ctx["own"] = [_clean(v["title"]) for v in sorted(own, key=lambda v: -v["ratio"])[:5] if v["ratio"] >= 1.2]
        L = d.get("learned") or {}
        ctx["theirs"] = [_clean(v["title"]) for v in (L.get("top_videos") or [])[:6]]
        ctx["advice"] = (L.get("advice") or [])[:3] + ((d.get("text") or {}).get("advice") or [])[:2]
        ctx["keywords"] = (L.get("hints") or {}).get("keywords", [])[:8]
        ctx["openings"] = [o["hook"] for o in (d.get("openings") or [])[:4]]
    except Exception: pass
    try:
        tr = insights.trending(insights.topic_for(j, c), wait=False)
        ctx["tags"] = [t["tag"] if isinstance(t, dict) else t for t in (tr.get("tags") or [])[:14]]
    except Exception: pass
    return ctx

def _check(title, c, ctx):
    t = _clean(title); w = _words(t); body = _words(c.get("text", "") + " " + (c.get("title") or ""))
    notes = []
    if len(t) > 70: notes.append("long: may be cut off")
    if not (w & body): notes.append("does not use any word from the clip")
    kw = [k for k in ctx.get("keywords", []) if k in t.lower()]
    return {"len": len(t), "grounded": bool(w & body), "keywords": kw, "question": "?" in t or "؟" in t, "number": bool(re.search(r"\d", t)), "notes": notes}

def suggest(jid, cid, n=6):
    j = jobs.load(jid); c = next((x for x in j["clips"] if str(x["id"]) == str(cid)), None)
    if not c: raise KeyError(cid)
    ctx = context(j, c); lang = c.get("lang") or (j.get("settings") or {}).get("language") or ""
    base = {"clip": {"id": c["id"], "title": c.get("title") or "", "text": (c.get("text") or "")[:300]}, "context_used": {k: len(v) for k, v in ctx.items()}}
    if not (llm.model_id("rating") and llm.provider("rating")):
        return {**base, "ai": False, "titles": [], "message": "No AI model is connected. Connect one in Settings, AI and agents, and the suggestions will appear here."}
    know = []
    if ctx["own"]: know.append("Your own best titles: " + " | ".join(ctx["own"]))
    if ctx["theirs"]: know.append("Titles of standout shorts from similar channels: " + " | ".join(ctx["theirs"]))
    if ctx["keywords"]: know.append("Words common in standout titles: " + ", ".join(ctx["keywords"]))
    if ctx["advice"]: know.append("Measured patterns: " + " ".join(ctx["advice"]))
    if ctx["openings"]: know.append("How their best shorts open: " + " | ".join(ctx["openings"]))
    if ctx["tags"]: know.append("Trending tags now: " + ", ".join(ctx["tags"]))
    sysmsg = ("You write titles for short vertical videos. Write in the same language as the clip's speech" + (f" ({lang})" if lang else "") + ". "
              f"Give {n} different title options, each at most 60 characters, that truthfully describe what happens in this clip: no promise the clip does not keep, no invented facts, at most one emoji, do not add #Shorts. "
              "Vary the style (a question, a statement, a number, a hook). Use the reference material only for style and wording, never copy a title. "
              'Also write a description of at most 2 short sentences, and 8 hashtags (without the # sign). Reply ONLY with JSON: {"titles":[{"t":"...","why":"max 8 words"}],"description":"...","hashtags":["..."]}')
    user = f"CLIP SPEECH:\n{(c.get('text') or '')[:1500]}\n\nCURRENT TITLE: {c.get('title') or ''}\nSOURCE VIDEO: {j.get('title') or ''}\n\n" + ("\n".join(know) if know else "No reference material yet.")
    r = llm.chat_json(sysmsg, user, max_tokens=1200, role="rating")
    if not isinstance(r, dict) or not isinstance(r.get("titles"), list): return {**base, "ai": True, "titles": [], "message": "The AI model did not give a usable answer. Try again."}
    out, seen = [], set()
    for x in r["titles"]:
        t = _clean(x.get("t") if isinstance(x, dict) else str(x))[:90]
        if len(t) < 4 or t.lower() in seen: continue
        seen.add(t.lower()); out.append({"title": t, "why": (x.get("why") if isinstance(x, dict) else "") or "", "check": _check(t, c, ctx)})
    tags = [re.sub(r"[^\w]", "", str(h)).lower() for h in (r.get("hashtags") or [])][:10]
    return {**base, "ai": True, "titles": out[:n], "description": str(r.get("description") or "")[:300], "hashtags": [h for h in tags if h], "has_reference": bool(know)}
