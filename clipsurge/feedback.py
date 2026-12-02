# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Clip comments: what you say is wrong with a clip.

- Each comment is kept on this computer in data/learning/feedback.jsonl (never shared with the community model).
- Comments about timing ("starts too late", "ends too early") move the edges of future clips in that project.
- Comments about the content ("boring", "wrong topic", or your own words) are given to the AI model when it rates moments.
- "Redo" re-times one clip with the comment in mind (AI model if connected, otherwise simple rules) and keeps the old
  timing so it can be undone."""
import json, re, threading, time
from . import learn

FILE = learn.DIR / "feedback.jsonl"
_lock = threading.Lock()

KINDS = {   # kind: (label shown in the app, pattern)
    "starts_late": ("Starts too late", r"start\w* (too |a bit |way )?late|cut\w* off (at )?the (start|beginning)|missing (the )?(context|setup|start|beginning|question)|starts? (in the )?mid|need\w* more (at the start|before)|joins? (in the )?middle|no context"),
    "starts_early": ("Starts too early", r"start\w* (too |a bit |way )?(early|soon)|slow (start|intro)|takes? (too long|forever) to get (going|to the point)|too much (before|at the start|intro)|long intro"),
    "ends_early": ("Ends too early", r"end\w* (too |a bit |way )?(early|soon|abrupt\w*)|cut\w* off (at )?the end|(does ?n.?t|doesnt) finish|missing (the )?(end\w*|punch ?line|payoff|answer|conclusion)|need\w* more (at the end|after)|cut\w* off before|(punch ?line|ending|end|payoff|answer|conclusion) (is |gets |was )?(cut|missing|chopped)"),
    "ends_late": ("Ends too late", r"end\w* (too |a bit |way )?late|drags? (on )?at the end|too much (at the end|after)|should (end|stop) (sooner|earlier)|goes on too long after"),
    "too_long": ("Too long", r"too long|drags|way longer than|make it shorter|cut it down|shorter"),
    "too_short": ("Too short", r"too short|make it longer|longer|over too fast"),
    "boring": ("Boring", r"boring|not (funny|interesting|engaging)|nothing happens|dull|\bmeh\b|weak|no hook|no payoff|flat"),
    "off_topic": ("Wrong topic", r"off[- ]?topic|not what i (want|asked|look)|wrong (topic|moment|part|thing)|not relevant|irrelevant|don.?t care about"),
    "crop": ("Bad crop", r"crop|framing|face (is )?(cut|off)|can.?t see|off ?screen|zoom"),
    "captions": ("Caption problem", r"caption|subtitle|typo|text (is )?wrong|wrong words?"),
}
TIMING = {"starts_late", "starts_early", "ends_early", "ends_late", "too_long", "too_short"}
CONTENT = {"boring", "off_topic"}

def classify(text):
    t = (text or "").lower()
    out = [k for k, (_, rx) in KINDS.items() if re.search(rx, t)]
    if "too_long" in out and ("ends_late" in out or "starts_early" in out): out.remove("too_long")
    if "too_short" in out and ("ends_early" in out or "starts_late" in out): out.remove("too_short")
    return out

def labels(): return {k: v[0] for k, v in KINDS.items()}

def _read():
    if not FILE.exists(): return []
    out = []
    for line in FILE.read_text("utf-8").splitlines():
        try: out.append(json.loads(line))
        except Exception: pass
    return out

def record(project, jid, clip, text, kinds=None):
    """Save one comment. Returns the stored record."""
    text = (text or "").strip()[:500]
    if not text: return None
    kinds = kinds if kinds is not None else classify(text)
    rec = {"t": int(time.time()), "p": project or "inbox", "j": jid, "c": clip["id"], "text": text, "kinds": kinds,
           "s": round(float(clip.get("start", 0)), 2), "e": round(float(clip.get("end", 0)), 2),
           "about": " ".join(str(clip.get("title") or clip.get("text") or "").split()[:12])}
    learn.DIR.mkdir(parents=True, exist_ok=True)
    with _lock, open(FILE, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if set(kinds) & CONTENT or not set(kinds) & (TIMING | {"crop", "captions"}):   # the moment itself was the problem
        try: learn.log_event(project, jid, clip, "comment")
        except Exception: pass
    return rec

def _recent(project, n=40):
    rs = _read(); mine = [r for r in rs if r.get("p") == (project or "inbox")]
    return (mine if len(mine) >= 3 else rs)[-n:]

def notes_for(project, n=8):
    """Recent comments about what was wrong with picked moments, for the AI rating prompt."""
    rs = [r for r in _recent(project) if not set(r.get("kinds") or []) <= (TIMING | {"crop", "captions"}) or not r.get("kinds")]
    lines = []
    for r in reversed(rs):
        line = f'"{r["text"][:160]}"' + (f' (about a clip on: {r["about"][:70]})' if r.get("about") else "")
        if line not in lines: lines.append(line)
        if len(lines) >= n: break
    return lines

def edge_bias(project):
    """Seconds to move future clip starts earlier (+) or later (-) and ends later (+) or earlier (-), from timing comments.
    Needs at least 2 more comments one way than the other; capped so one bad week cannot wreck the clips."""
    rs = _recent(project); ks = [k for r in rs for k in (r.get("kinds") or [])]
    d_start = ks.count("starts_late") - ks.count("starts_early"); d_end = ks.count("ends_early") - ks.count("ends_late")
    s = max(-4.0, min(6.0, 1.5 * d_start)) if abs(d_start) >= 2 else 0.0
    e = max(-4.0, min(6.0, 1.5 * d_end)) if abs(d_end) >= 2 else 0.0
    return round(s, 1), round(e, 1)

def apply_bias(s, e, segs, minlen, maxlen, duration, bias):
    """Move a clip's edges by the learned bias, landing on sentence (segment) boundaries."""
    bs, be = bias
    if bs > 0:
        prev = [x["s"] for x in segs if s - bs - 1.0 <= x["s"] < s - 0.3]
        if prev and e - min(prev) <= maxlen: s = min(prev)
    elif bs < 0:
        nxt = [x["s"] for x in segs if s + 0.3 < x["s"] <= s - bs + 1.0]
        if nxt and e - max(nxt) >= minlen: s = max(nxt)
    if be > 0:
        nxt = [x["e"] for x in segs if e + 0.3 < x["e"] <= e + be + 1.0]
        if nxt and max(nxt) - s <= maxlen: e = min(duration, max(nxt))
    elif be < 0:
        prev = [x["e"] for x in segs if e + be - 1.0 <= x["e"] < e - 0.3]
        if prev and min(prev) - s >= minlen: e = min(prev)
    return s, e

def summary(project=None):
    rs = _recent(project, 200); b = edge_bias(project); counts = {}
    for r in rs:
        for k in r.get("kinds") or ["other"]: counts[k] = counts.get(k, 0) + 1
    return {"comments": len(rs), "counts": counts, "bias": {"start_earlier": b[0], "end_later": b[1]}}

# ------------------------------------------------------------------ redo one clip
def plan_redo(s, e, segs, kinds, minlen, maxlen, duration):
    """Rule-based new timing for a clip, from the comment kinds. Returns (start, end) or None when timing cannot fix it."""
    ns, ne = s, e
    before = [x for x in segs if x["e"] <= s + 0.3]; after = [x for x in segs if x["s"] >= e - 0.3]
    inside = [x for x in segs if x["s"] >= s - 0.3 and x["e"] <= e + 0.3]
    def earlier(n):
        nonlocal ns
        c = [x["s"] for x in before[-n:] if ne - x["s"] <= maxlen and s - x["s"] <= 25]
        if c: ns = min(c)
    def later(n):
        nonlocal ne
        c = [x["e"] for x in after[:n] if x["e"] - ns <= maxlen and x["e"] - e <= 25]
        if c: ne = min(duration, max(c))
    if "starts_late" in kinds: earlier(2)
    if "ends_early" in kinds: later(2)
    if "too_short" in kinds: earlier(1); later(1)
    if "starts_early" in kinds and len(inside) > 1 and ne - inside[1]["s"] >= minlen * 0.8: ns = inside[1]["s"]
    if ("ends_late" in kinds or "too_long" in kinds) and len(inside) > 1 and inside[-2]["e"] - ns >= minlen * 0.8: ne = inside[-2]["e"]
    if "too_long" in kinds and ne - ns > maxlen * 0.75 and len(inside) > 2 and ne - inside[1]["s"] >= minlen * 0.8: ns = inside[1]["s"]
    if abs(ns - s) < 0.3 and abs(ne - e) < 0.3: return None
    return round(ns, 2), round(ne, 2)

def ai_redo(s, e, segs, note, minlen, maxlen, duration, title=""):
    """Ask the AI model for a better cut around the same moment, following the comment. Picks line numbers, never times."""
    from . import llm
    if not llm.model_id("rating"): return None
    idx = [k for k, x in enumerate(segs) if x["e"] >= s - 75 and x["s"] <= e + 75]
    if not idx: return None
    a, b = idx[0], idx[-1]
    cur = [k for k in idx if segs[k]["s"] >= s - 0.5 and segs[k]["e"] <= e + 0.5] or [k for k in idx if segs[k]["e"] > s and segs[k]["s"] < e]
    fmt = lambda t: f"{int(t) // 60}:{int(t) % 60:02d}"
    lines = "\n".join(f"[{k}] ({fmt(segs[k]['s'])}) {segs[k]['text'][:240]}" for k in range(a, b + 1))
    res = llm.chat_json(
        "You fix a short clip cut out of a longer video. You get numbered transcript lines, the current clip (line X to line Y) and the creator's comment "
        "about what is wrong with it. Choose new first and last lines that fix the comment. Stay on the same moment unless the comment says the moment "
        f"itself is wrong; then pick the best nearby moment instead. The clip must be between {int(minlen)} and {int(maxlen)} seconds and must make sense "
        "on its own. If the comment asks for a different title, also write one in the transcript's language (max 8 words), else leave title empty. "
        'Reply ONLY with JSON: {"from":number,"to":number,"title":"","why":"one short sentence"}',
        f"Current clip: line {cur[0] if cur else a} to line {cur[-1] if cur else b}. Current title: {title}\nComment: {note[:400]}\n{lines}",
        max_tokens=500, role="rating")
    try: f, t = int(res["from"]), int(res["to"])
    except Exception: return None
    if not (a <= f <= t <= b): return None
    ns, ne = segs[f]["s"], segs[t]["e"]
    if not (minlen * 0.7 <= ne - ns <= maxlen + 3): return None
    return {"start": round(ns, 2), "end": round(min(duration, ne), 2), "title": str(res.get("title") or "").strip()[:90], "why": str(res.get("why") or "")[:200]}

def fits(kinds, s, e, ns, ne):
    """Does a new cut actually do what the comment asked? (An AI answer that moves the wrong way is not used.)"""
    if "starts_late" in kinds and ns > s - 1.0: return False
    if "starts_early" in kinds and ns < s + 1.0: return False
    if "ends_early" in kinds and ne < e + 1.0: return False
    if "ends_late" in kinds and ne > e - 1.0: return False
    if "too_long" in kinds and (ne - ns) > (e - s) - 1.0: return False
    if "too_short" in kinds and (ne - ns) < (e - s) + 1.0: return False
    return True

def redo(jid, cid, note=None):
    """Re-time one clip with the comment in mind and queue it for rendering. Keeps the old timing for undo."""
    from . import jobs, analyze
    from .config import JOBS
    job = jobs.load(jid); c = next((x for x in job["clips"] if x["id"] == cid), None)
    if not c: raise KeyError("clip")
    note = (note or c.get("note") or "").strip()
    if not note: raise ValueError("Write what is wrong with the clip first.")
    st = job.get("settings") or {}; minlen, maxlen = float(st.get("minlen", 15)), float(st.get("maxlen", 60))
    duration = float((job.get("info") or {}).get("duration") or c["end"] + 60)
    tr = analyze.load_transcript(JOBS / jid / "transcript.json"); segs = [x for x in tr["segments"] if x["text"].strip()]
    kinds = classify(note); how = "rules"; why = ""; title = ""
    r = None
    try: r = ai_redo(c["start"], c["end"], segs, note, minlen, maxlen, duration, c.get("title", ""))
    except Exception: r = None
    if r and r["title"].strip().lower() == (c.get("title") or "").strip().lower(): r["title"] = ""
    if r and not fits(kinds, c["start"], c["end"], r["start"], r["end"]): r = None      # moved the wrong way: use the rules instead
    if r and (abs(r["start"] - c["start"]) > 0.3 or abs(r["end"] - c["end"]) > 0.3 or r["title"]):
        ns, ne, title, why, how = r["start"], r["end"], r["title"], r["why"], "ai"
    else:
        p = plan_redo(c["start"], c["end"], segs, kinds, minlen, maxlen, duration)
        if not p:
            msg = ("Changing the timing cannot fix this one. Delete it, and Clipsurge will remember your comment when it picks moments."
                   if set(kinds) & CONTENT or not kinds else
                   "Use the editor for this: the comment is about the crop or the captions, not the timing." if set(kinds) & {"crop", "captions"} else
                   "The clip is already at the nearest sentence edges, so there was nothing to move.")
            return {"changed": False, "message": msg, "kinds": kinds}
        ns, ne = p
    prev = {"start": c["start"], "end": c["end"], "title": c.get("title", "")}
    def f(j):
        x = next(y for y in j["clips"] if y["id"] == cid)
        x["redo_prev"] = prev; x["start"], x["end"] = ns, ne; x["note"] = note
        if title: x["title"] = title
        if x.get("approved", True): x["status"] = "queued"
    job = jobs.update(jid, f); jobs.rerender(jid, [cid])
    try: learn.log_event(job.get("project"), jid, next(y for y in job["clips"] if y["id"] == cid), "edit")
    except Exception: pass
    d0, d1 = ns - prev["start"], ne - prev["end"]
    parts = []
    if abs(d0) > 0.3: parts.append(f"start {abs(d0):.1f} s {'earlier' if d0 < 0 else 'later'}")
    if abs(d1) > 0.3: parts.append(f"end {abs(d1):.1f} s {'later' if d1 > 0 else 'earlier'}")
    if title: parts.append(f'new title "{title}"')
    return {"changed": True, "how": how, "why": why, "message": "Re-making the clip: " + (", ".join(parts) or "same timing") + ".",
            "start": ns, "end": ne, "title": title, "kinds": kinds}

def undo(jid, cid):
    from . import jobs
    out = {}
    def f(j):
        x = next(y for y in j["clips"] if y["id"] == cid); p = x.pop("redo_prev", None)
        if not p: raise ValueError("Nothing to undo.")
        x["start"], x["end"], x["title"] = p["start"], p["end"], p.get("title", x.get("title", ""))
        if x.get("approved", True): x["status"] = "queued"
        out.update(p)
    jobs.update(jid, f); jobs.rerender(jid, [cid]); return out
