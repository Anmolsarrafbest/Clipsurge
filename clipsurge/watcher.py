# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Source watcher (experimental). Follows YouTube channels you name. When one posts a new video, Clipsurge adds it to a project
and makes clips with that project's settings. Nothing is ever posted for you: the clips wait for your review.
New videos are found through each channel's public RSS feed, so it costs no YouTube quota."""
import json, re, threading, time, urllib.request, xml.etree.ElementTree as ET
from uuid import uuid4

from . import jobs, projects, netssl
from .config import DATA

DB = DATA / "watch.json"
_lock = threading.Lock(); STATE = {"busy": False, "last": 0}
EVERY = 30 * 60                     # seconds between automatic checks
MAX_QUEUE = 2                       # new videos queued per channel per check, so the PC is not flooded

def _load():
    try: return json.loads(DB.read_text("utf-8"))
    except Exception: return {"items": [], "log": []}

def _save(d):
    tmp = DB.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    for attempt in range(30):
        try:
            tmp.replace(DB)
            return
        except PermissionError:
            if attempt == 29:
                raise
            time.sleep(0.05)

def _note(d, msg): d["log"] = ([{"t": int(time.time()), "msg": msg}] + d.get("log", []))[:40]

def resolve(q):
    """channel link, @handle, UC id or name -> (channel_id, name)."""
    import yt_dlp
    q = (q or "").strip()
    if not q: raise ValueError("Type a channel link or @handle")
    m = re.search(r"(UC[\w-]{22})", q)
    if m: cid = m.group(1); name = ""
    else:
        url = q if q.startswith("http") else ("https://www.youtube.com/" + (q if q.startswith("@") else "@" + q.replace(" ", "")))
        if "/watch" in url or "youtu.be/" in url: raise ValueError("That is a video link. Paste the channel's link or @handle.")
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "extract_flat": True, "playlistend": 1, "no_warnings": True, "socket_timeout": 15}) as y:
                i = y.extract_info(url.rstrip("/") + ("/videos" if "/videos" not in url else ""), download=False)
        except Exception: raise ValueError("Could not find that channel")
        cid = i.get("channel_id") or i.get("uploader_id") or ""; name = (i.get("channel") or i.get("uploader") or i.get("title") or "").strip()
        if not re.fullmatch(r"UC[\w-]{22}", cid or ""): raise ValueError("Could not find that channel")
    return cid, name

def feed(cid):
    """[(video_id, title, published_ts)] newest first, from the channel's RSS feed."""
    req = urllib.request.Request(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=20, context=netssl.context()).read()
    ns = {"a": "http://www.w3.org/2005/Atom", "y": "http://www.youtube.com/xml/schemas/2015"}; out = []
    root = ET.fromstring(raw)
    for e in root.findall("a:entry", ns):
        vid = e.findtext("y:videoId", "", ns); pub = e.findtext("a:published", "", ns)
        try: ts = time.mktime(time.strptime(pub[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except Exception: ts = 0
        out.append((vid, e.findtext("a:title", "", ns), ts))
    return out, (root.findtext("a:title", "", ns) or "")

def _info(vid):
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "no_warnings": True, "socket_timeout": 15}) as y:
        i = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
    return {"dur": int(i.get("duration") or 0), "live": i.get("live_status") in ("is_live", "is_upcoming", "post_live"), "shorts": "/shorts/" in (i.get("webpage_url") or "")}

def add(q, project, min_minutes=5, max_hours=4, count=None):
    cid, name = resolve(q)
    try: projects.get(project)
    except Exception: raise ValueError("Pick a project first")
    try: vids, t = feed(cid)
    except Exception: raise ValueError("Could not read this channel's feed")
    it = {"id": uuid4().hex, "channel": cid, "name": name or t, "project": project, "min_min": float(min_minutes), "max_h": float(max_hours),
          "since": time.time(), "seen": [v[0] for v in vids], "paused": False, "queued": 0, "last_check": None, "last_video": None, "error": ""}
    with _lock:
        d = _load()
        if any(i["channel"] == cid for i in d["items"]):
            raise ValueError("You already follow this channel")
        d["items"].append(it)
        _note(d, f"Now following {it['name']}. Only videos posted from now on are clipped.")
        _save(d)
    return it

def check_one(d, it, *, check_subscription=False):
    """Look for new videos of one channel. Returns the list of jobs started."""
    started = []
    try: vids, _ = feed(it["channel"])
    except Exception as e: it["error"] = "Could not read the feed (" + type(e).__name__ + ")"; it["last_check"] = int(time.time()); return started
    it["error"] = ""; it["last_check"] = int(time.time()); seen = dict.fromkeys(it["seen"])
    for vid, title, ts in sorted(vids, key=lambda v: v[2]):
        if vid in seen: continue
        if len(started) >= MAX_QUEUE: break                       # the rest stay unseen and are picked up on the next check
        if ts and ts < it["since"] - 3600:
            seen[vid] = None
            continue
        try: inf = _info(vid)
        except Exception: continue  # Replay metadata may not be ready yet.
        if inf["live"]:
            _note(d, f'Waiting for live replay "{title[:50]}" ({it["name"]})')
            continue
        why = ("shorts are not clipped again" if inf["shorts"] or 0 < inf["dur"] <= 180 else
               f"shorter than {it['min_min']:g} minutes" if inf["dur"] < it["min_min"] * 60 else f"longer than {it['max_h']:g} hours" if inf["dur"] > it["max_h"] * 3600 else "")
        if why: seen[vid] = None; _note(d, f"Skipped \"{title[:50]}\" ({it['name']}): {why}"); continue
        try:
            with _lock:
                if check_subscription:
                    current = next((item for item in _load()["items"] if item["id"] == it["id"]), None)
                    if current is None or current.get("paused") != it.get("paused"):
                        break
                j = jobs.create("https://www.youtube.com/watch?v=" + vid, {}, it["project"])
            seen[vid] = None
            started.append(j["id"]); it["queued"] += 1; it["last_video"] = title[:80]; _note(d, f"Queued \"{title[:50]}\" from {it['name']}")
        except Exception as e: _note(d, f"Could not queue \"{title[:40]}\": {str(e)[:80]}")
    it["seen"] = list(seen)[-300:]
    return started

def check_all(force=False):
    with _lock:
        if STATE["busy"]:
            return 0
        STATE["busy"] = True
    n = 0
    try:
        for it in _load()["items"]:
            if it.get("paused") and not force:
                continue
            updates = {"log": []}
            n += len(check_one(updates, it, check_subscription=True))
            with _lock:
                latest = _load()
                current = next((item for item in latest["items"] if item["id"] == it["id"]), None)
                if current is not None:
                    for field in ("seen", "queued", "last_check", "last_video", "error"):
                        current[field] = it[field]
                    latest["log"] = (updates["log"] + latest.get("log", []))[:40]
                    _save(latest)
        STATE["last"] = int(time.time())
    finally:
        with _lock:
            STATE["busy"] = False
    return n


def remove(wid):
    with _lock:
        d = _load()
        d["items"] = [i for i in d["items"] if i["id"] != wid]
        _save(d)


def pause(wid, on):
    with _lock:
        d = _load()
        for i in d["items"]:
            if i["id"] == wid:
                i["paused"] = bool(on)
        _save(d)


def view():
    d = _load(); names = {p["id"]: p.get("name") or p["id"] for p in projects.all_projects()}
    for i in d["items"]: i["project_name"] = names.get(i["project"], i["project"])
    return {"items": d["items"], "log": d.get("log", []), "busy": STATE["busy"], "last": STATE["last"], "every_min": EVERY // 60, "projects": [{"id": k, "name": v} for k, v in names.items()]}

def start():
    def loop():
        time.sleep(90)
        while True:
            try:
                if _load()["items"]: check_all()
            except Exception: pass
            time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True, name="watcher").start()
