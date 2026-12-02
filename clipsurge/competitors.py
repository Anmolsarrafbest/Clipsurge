# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Competitor checker (experimental). Reads your YouTube channel, finds similar channels, studies what works for them
and turns it into plain advice (clip length, title habits, posting times, topic words). Uses only YouTube's official API
through your own sign in. Nothing is sent anywhere else."""
import json, re, statistics, threading, time, calendar, collections
from . import settings, youtube
from .config import DATA

DB = DATA / "competitors.json"
_lock = threading.Lock()
STATE = {"busy": False, "msg": "", "pct": 0, "error": ""}
STOP = set("the a an and or of to in on for with is are was were be been it its this that these those you your i me my we our they them he she his her "
           "what who why how when where which can will just not no yes so but if at by from as do does did done have has had get got make made "
           "video videos short shorts new full part official best top first one all more most very really than then there here about into out up now like know still even also way back going see "
           "من في على الى إلى عن مع هذا هذه ده دي كده ايه ازاي لما بعد قبل كل".split())

def _load():
    try: return json.loads(DB.read_text("utf-8"))
    except Exception: return {"tracked": {}, "suggested": {}, "learned": None, "use_in_clipping": False, "fetched": None, "own": None}

def _save(d):
    with _lock:
        tmp = DB.with_suffix(".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
        for _ in range(30):
            try: tmp.replace(DB); return
            except PermissionError: time.sleep(0.05)

def _yt():
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=youtube._creds(), cache_discovery=False)

def _set(msg, pct=None):
    STATE["msg"] = msg
    if pct is not None: STATE["pct"] = pct

def _secs(iso):
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    d, h, mi, s = (int(x or 0) for x in m.groups()) if m else (0, 0, 0, 0)
    return d * 86400 + h * 3600 + mi * 60 + s

def words(text):
    return [w for w in re.findall(r"[A-Za-z\u0600-\u06FF][A-Za-z0-9\u0600-\u06FF']{2,}", (text or "").lower()) if w not in STOP]

# ------------------------------------------------------------------ channels and videos
def _channel_row(it):
    s = it.get("statistics", {}); sn = it.get("snippet", {})
    return {"id": it["id"], "name": sn.get("title", ""), "handle": sn.get("customUrl", ""), "subs": None if s.get("hiddenSubscriberCount") else int(s.get("subscriberCount", 0)),
            "videos": int(s.get("videoCount", 0)), "views": int(s.get("viewCount", 0)), "uploads": (it.get("contentDetails", {}).get("relatedPlaylists", {}) or {}).get("uploads")}

def _channels(yt, **kw):
    r = yt.channels().list(part="snippet,statistics,contentDetails", **kw).execute()
    return [_channel_row(i) for i in r.get("items", [])]

def own_channel(yt):
    r = _channels(yt, mine=True)
    return r[0] if r else None

def recent_videos(yt, uploads, n=40):
    ids, tok = [], None
    while len(ids) < n and uploads:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=min(50, n - len(ids)), pageToken=tok).execute()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]; tok = r.get("nextPageToken")
        if not tok: break
    out = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            s = it.get("statistics", {}); sn = it.get("snippet", {})
            out.append({"id": it["id"], "title": sn.get("title", ""), "pub": sn.get("publishedAt"), "dur": _secs(it["contentDetails"].get("duration")),
                        "views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)), "tags": (sn.get("tags") or [])[:10]})
    return out

def _age_days(pub):
    try: return max(2.0, (time.time() - calendar.timegm(time.strptime(pub[:19], "%Y-%m-%dT%H:%M:%S"))) / 86400)
    except Exception: return None

def score_videos(vs):
    """views per day for each video, compared with the channel's own typical video (ratio 2 = twice as good as usual)."""
    for v in vs:
        a = _age_days(v["pub"]); v["vpd"] = round(v["views"] / a, 2) if a else None
    base = statistics.median([v["vpd"] for v in vs if v["vpd"] is not None] or [0]) or None
    for v in vs: v["ratio"] = round(v["vpd"] / base, 2) if (base and v["vpd"] is not None) else None
    return vs

# ------------------------------------------------------------------ finding similar channels
def topics_for(own_videos, extra=()):
    c = collections.Counter(w for v in own_videos for w in set(words(v["title"] + " " + " ".join(v["tags"]))))
    for e in extra:
        for w in words(e): c[w] += 3
    top = [w for w, _ in c.most_common(8)]
    return [" ".join(top[i:i + 2]) for i in range(0, min(len(top), 6), 2)] or top[:1]

MAX_TOPICS = 4      # each topic is 2 YouTube searches = 200 of the 10,000 daily quota units

def split_topics(topics):
    """(topics that will be searched, topics left out because of the limit)"""
    allq = list(dict.fromkeys(t.strip() for t in re.split(r"[,;\n]", topics or "") if t.strip()))
    return allq[:MAX_TOPICS], allq[MAX_TOPICS:]

def discover(yt, own, queries, per=50):
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 120 * 86400)); hit = collections.Counter(); first = {}
    for q in queries:
        _set(f"Searching YouTube for \"{q}\"")
        for order in ("relevance", "viewCount"):
            r = yt.search().list(part="snippet", q=q, type="video", videoDuration="short", order=order, publishedAfter=since, maxResults=per).execute()
            for it in r.get("items", []):
                cid = it["snippet"]["channelId"]
                if cid != own["id"]: hit[cid] += 1; first.setdefault(cid, q)
    ids = [c for c, _ in hit.most_common(60)]; rows = []
    for i in range(0, len(ids), 50):
        rows += _channels(yt, id=",".join(ids[i:i + 50]))
    mine = own.get("subs") or 0
    for r in rows:
        r["hits"] = hit[r["id"]]; r["query"] = first.get(r["id"], "")
        sub = r["subs"] or 0; r["near"] = (mine == 0) or (0.05 * mine <= sub <= max(200 * mine, 5000))       # peers, not giants
    rows = [r for r in rows if r["videos"] >= 5]
    rows.sort(key=lambda r: (not r["near"], -r["hits"], -(r["subs"] or 0)))
    return rows[:15]

# ------------------------------------------------------------------ learning
def _emoji(t): return bool(re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", t))
def _feats(v):
    t = v["title"]
    return {"question": "?" in t or "؟" in t, "number": bool(re.search(r"\d", t)), "caps": bool(re.search(r"\b[A-Z]{3,}\b", t)),
            "emoji": _emoji(t), "hashtag": "#" in t, "short title (6 words or fewer)": len(t.split()) <= 6, "long title (12 words or more)": len(t.split()) >= 12}

def learn(own_vids, comp):
    """comp: {channel_id: {"name", "videos": [...]}}. Returns advice backed by counts, or says there is not enough data."""
    shorts = [dict(v, ch=c) for c, d in comp.items() for v in d.get("videos", []) if 8 <= v["dur"] <= 180 and v.get("ratio") is not None]
    out = {"n_channels": len(comp), "n_videos": len(shorts), "advice": [], "hints": {}}
    if len(shorts) < 30 or len(comp) < 2:
        out["advice"].append("Not enough data yet. Add more competitors or wait until they have posted more shorts."); return out
    top = [v for v in shorts if v["ratio"] >= 2.0]; rest = [v for v in shorts if v["ratio"] < 2.0]
    out["n_hits"] = len(top)
    if len(top) < 8: out["advice"].append(f"Only {len(top)} standout videos so far (videos that did at least twice as well as their own channel's usual). Advice below is weak."); 
    q = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(p * len(xs)))] if xs else None
    if top:
        d = [v["dur"] for v in top]; lo, med, hi = q(d, .25), statistics.median(d), q(d, .75)
        out["length"] = {"low": lo, "median": med, "high": hi, "all_median": statistics.median([v["dur"] for v in shorts])}
        out["hints"].update(length=[round(lo), round(hi)])
        mine = [v["dur"] for v in own_vids if 8 <= v["dur"] <= 180]
        mm = f" Your shorts have a median of {statistics.median(mine):.0f} s." if mine else ""
        out["advice"].append(f"Standout shorts run {lo:.0f} to {hi:.0f} seconds (median {med:.0f} s, against {out['length']['all_median']:.0f} s for all their shorts).{mm}")
    pat = []
    for k in _feats(shorts[0]):
        a = sum(_feats(v)[k] for v in top) / max(1, len(top)); b = sum(_feats(v)[k] for v in rest) / max(1, len(rest)); pat.append((k, a, b))
    for k, a, b in sorted(pat, key=lambda x: -abs(x[1] - x[2])):
        if abs(a - b) >= 0.15 and len(top) >= 8: out["advice"].append(f"Titles of standout shorts {'use' if a > b else 'avoid'} {k} more: {a:.0%} of standouts against {b:.0%} of the rest.")
    chans = collections.defaultdict(set)
    for v in top:
        for w in set(words(v["title"] + " " + " ".join(v["tags"]))): chans[w].add(v["ch"])
    ta = collections.Counter(w for v in top for w in set(words(v["title"] + " " + " ".join(v["tags"]))) if len(chans[w]) >= 2); tb = collections.Counter(w for v in rest for w in set(words(v["title"] + " " + " ".join(v["tags"]))))
    kw = []
    for w, n in ta.items():
        if n >= 3: kw.append((w, n, (n / len(top)) / ((tb[w] + 0.5) / max(1, len(rest)))))
    kw.sort(key=lambda x: -(x[2] * min(x[1], 8)))
    out["keywords"] = [{"word": w, "in_hits": n, "lift": round(l, 1)} for w, n, l in kw[:12]]
    out["hints"]["keywords"] = [w for w, n, l in kw[:8] if l >= 1.5]
    if out["keywords"]: out["advice"].append("Words that show up in standout titles far more than elsewhere: " + ", ".join(k["word"] for k in out["keywords"][:8]) + ".")
    slots = collections.defaultdict(list)
    for v in shorts:
        try: t = time.localtime(calendar.timegm(time.strptime(v["pub"][:19], "%Y-%m-%dT%H:%M:%S")))
        except Exception: continue
        slots[(t.tm_wday, t.tm_hour // 3 * 3)].append(v["ratio"])
    good = sorted(((statistics.median(r), k, len(r)) for k, r in slots.items() if len(r) >= 4), reverse=True)[:3]
    days = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
    out["best_times"] = [{"day": days[k[0]], "from": k[1], "to": k[1] + 3, "wday": k[0], "hour": k[1], "ratio": round(m, 2), "n": n} for m, k, n in good]
    if good: out["advice"].append("Best posting windows (your time zone): " + "; ".join(f"{b['day']} {b['from']:02d}:00 to {b['to']:02d}:00 (x{b['ratio']}, {b['n']} videos)" for b in out["best_times"]) + ".")
    out["top_videos"] = [{"title": v["title"], "channel": comp[v["ch"]]["name"], "ratio": v["ratio"], "views": v["views"], "dur": v["dur"], "id": v["id"]} for v in sorted(top, key=lambda v: -v["ratio"])[:8]]
    out["caveat"] = "Based on public numbers only. It shows what went with success, not what caused it."
    return out

# ------------------------------------------------------------------ jobs
def _run(fn):
    if STATE["busy"]: return False
    def go():
        STATE.update(busy=True, msg="Starting", pct=0, error="")
        try: fn()
        except Exception as e:
            STATE["error"] = (f"{type(e).__name__}: {e}")[:300]
            if "quota" in str(e).lower(): STATE["error"] = "YouTube's daily limit for this app is used up. Try again tomorrow."
        finally: STATE.update(busy=False, pct=100, msg="")
    threading.Thread(target=go, daemon=True, name="competitors").start(); return True

def _study(yt, d, ids):
    comp = d.setdefault("channels", {})
    for n, cid in enumerate(ids):
        ch = d["tracked"].get(cid) or d["suggested"].get(cid)
        _set(f"Reading {ch['name'] if ch else cid}", 30 + 60 * n / max(1, len(ids)))
        if not ch.get("uploads"): ch = (_channels(yt, id=cid) or [ch])[0]
        vs = score_videos(recent_videos(yt, ch["uploads"], 40))
        comp[cid] = {"name": ch["name"], "videos": vs, "read": int(time.time())}
    for cid in list(comp):
        if cid not in d["tracked"]: comp.pop(cid)

def refresh(find=False, topics=""):
    def job():
        if not youtube.can_read(): raise RuntimeError("YouTube is connected without permission to read. Reconnect it in Settings.")
        yt = _yt(); d = _load(); _set("Reading your channel", 5)
        own = own_channel(yt)
        if not own: raise RuntimeError("No YouTube channel found for this sign in")
        mine = score_videos(recent_videos(yt, own["uploads"], 40)); d["own"] = {**own, "videos": mine}
        if find or not d["tracked"] and not d["suggested"]:
            extra = []
            try:
                from . import projects
                for p in projects.all_projects(): extra += list((p.get("brief") or {}).get("ideas", []) or [])
            except Exception: pass
            qs, left = split_topics(topics); qs = qs or topics_for(mine, extra[:6]); d["queries"] = qs; d["topics_left"] = left
            rows = discover(yt, own, qs); d["suggested"] = {r["id"]: r for r in rows if r["id"] not in d["tracked"]}
        for _round in range(4):                                 # channels you added while this was running get studied too
            _study(yt, d, list(d["tracked"]))
            fresh = _load()
            if set(fresh["tracked"]) <= set(d.get("channels", {})) or _round == 3: break
            d["tracked"] = fresh["tracked"]
        _set("Reading their captions", 62)
        try:
            from . import comptext
            shorts = [v["id"] for c in d.get("channels", {}).values() for v in c["videos"] if 8 <= v["dur"] <= 180] + [v["id"] for v in mine if 8 <= v["dur"] <= 180]
            got = comptext.collect(shorts, lambda a, b: _set(f"Reading captions ({a}/{b})", 62 + 25 * a / max(1, b)))
            d["text_read"] = got
            _set("Learning from their words", 90)
            d["text"] = comptext.train(d.get("channels", {}), mine); d["openings"] = comptext.openings(d.get("channels", {}))
            d["text"]["advice"] = comptext.hook_advice(d.get("channels", {}))
        except Exception as e:
            d["text"] = {"used": False, "why": f"Could not read captions: {type(e).__name__}: {str(e)[:100]}"}
        _set("Learning from what works", 95)
        fresh = _load()
        d["tracked"] = fresh["tracked"]; d["use_in_clipping"] = fresh.get("use_in_clipping", False); d["use_text_model"] = fresh.get("use_text_model", True)
        if not (find or False): d["suggested"] = fresh["suggested"]
        else: d["suggested"] = {k: v for k, v in d["suggested"].items() if k not in d["tracked"]}
        for c in list(d.get("channels", {})):
            if c not in d["tracked"]: d["channels"].pop(c)
        d["learned"] = learn(mine, d.get("channels", {})); d["fetched"] = int(time.time()); _save(d)
    return _run(job)

def add(query):
    q = (query or "").strip()
    if not q: raise ValueError("Type a channel name, @handle or link")
    if not youtube.can_read(): raise ValueError("Connect YouTube first (Settings, Accounts)")
    yt = _yt(); m = re.search(r"youtube\.com/(?:channel/(UC[\w-]{20,})|@([\w.\-]+))", q); rows = []
    if m and m.group(1): rows = _channels(yt, id=m.group(1))
    elif m or q.startswith("@"): rows = _channels(yt, forHandle="@" + (m.group(2) if m else q[1:]))
    elif re.fullmatch(r"UC[\w-]{20,}", q): rows = _channels(yt, id=q)
    else:
        r = yt.search().list(part="snippet", q=q, type="channel", maxResults=1).execute().get("items", [])
        if r: rows = _channels(yt, id=r[0]["snippet"]["channelId"])
    if not rows: raise ValueError("Could not find that channel")
    d = _load(); ch = rows[0]; d["tracked"][ch["id"]] = ch; d["suggested"].pop(ch["id"], None); _save(d); return ch

def promote(cid):
    d = _load(); ch = d["suggested"].pop(cid, None)
    if ch: d["tracked"][cid] = ch; _save(d)
    return bool(ch)

def remove(cid):
    d = _load(); d["tracked"].pop(cid, None); d["suggested"].pop(cid, None); d.get("channels", {}).pop(cid, None)
    d["learned"] = learn((d.get("own") or {}).get("videos", []), d.get("channels", {})) if d.get("channels") else None; _save(d)

def set_use(on, which="words"):
    d = _load(); d["use_text_model" if which == "text" else "use_in_clipping"] = bool(on); _save(d)

def view():
    d = _load(); L = d.get("learned")
    chans = {c: {k: v for k, v in ch.items() if k != "uploads"} for c, ch in d["tracked"].items()}
    for c, x in d.get("channels", {}).items():
        if c in chans: chans[c]["read_videos"] = len(x.get("videos", [])); chans[c]["read"] = x.get("read")
    return {"connected": youtube.state().get("connected", False), "can_read": youtube.can_read(), "state": dict(STATE), "tracked": list(chans.values()),
            "suggested": list(d["suggested"].values()), "queries": d.get("queries", []), "topics_left": d.get("topics_left", []), "max_topics": MAX_TOPICS, "learned": L, "use_in_clipping": d.get("use_in_clipping", False),
            "fetched": d.get("fetched"), "text": d.get("text"), "openings": d.get("openings", []), "use_text_model": d.get("use_text_model", True), "own": {k: v for k, v in (d.get("own") or {}).items() if k not in ("videos", "uploads")} or None}

def text_model_on():
    return bool(_load().get("use_text_model", True))

def hints():
    """What the clipper may use: standout keywords (small push for matching moments). Only when you switched it on."""
    d = _load()
    if not d.get("use_in_clipping") or not d.get("learned"): return {}
    return d["learned"].get("hints") or {}
