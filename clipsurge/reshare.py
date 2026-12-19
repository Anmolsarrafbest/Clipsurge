# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Reshare finder: short, popular clips (memes, cute moments, fails...) that may be reposted with credit.

- Searches YouTube for videos under 4 minutes. By default only Creative Commons ones: their license allows reuse when the
  creator is credited. Other videos can be shown too, with a clear warning (credit alone is not permission).
- Resharing makes the whole short one clip in a project, writes "Credit: @channel" on screen, and puts a credit line
  with the original link into every upload description (manual, scheduled, YouTube and TikTok)."""
from .video_gpu import run_video
import json, re, subprocess, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PRESETS = {       # several searches per kind: YouTube returns only a handful of Creative Commons results per search
    "memes": ["funny meme", "meme", "meme compilation", "reaction meme", "viral meme"],
    "cute": ["cute puppy", "cute cat", "cute baby animals", "cute dog", "cute kitten", "cute animals"],
    "fails": ["funny fails", "fail", "epic fail", "try not to laugh"],
    "satisfying": ["satisfying", "oddly satisfying", "satisfying video"],
    "wholesome": ["wholesome", "heartwarming moment", "wholesome moment", "kindness"],
    "sports": ["amazing sports moment", "best goal", "incredible save", "sports highlight"],
    "pets": ["funny pets", "funny dog", "funny cat", "funny parrot"],
    "kids": ["funny kids", "baby laughing", "kids say the funniest things"],
}
SP_CC_SHORT = "EgQYATAB"       # YouTube search filters: under 4 minutes + Creative Commons
SP_SHORT = "EgIYAQ%3D%3D"      # under 4 minutes
SP_CC = "EgIwAQ%3D%3D"         # Creative Commons, any length (some short ones only show up here)
SP_CC_MED, SP_CC_LONG, SP_MED = "EgQYAzAB", "EgQYAjAB", "EgIYAw%3D%3D"   # 4 to 20 min / over 20 min (+ Creative Commons)
MAX_LEN = 180
VIDEO_MAX = 3 * 3600

def _ydl(opts=None):
    import yt_dlp
    return yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, **(opts or {})})

def is_cc(info):
    return "creative commons" in str(info.get("license") or "").lower()

def _details(url):
    try:
        with _ydl() as y: i = y.extract_info(url, download=False)
    except Exception: return None
    up = i.get("upload_date") or ""
    age = max(1.0, (time.time() - time.mktime(time.strptime(up, "%Y%m%d"))) / 86400) if len(up) == 8 else None
    handle = i.get("uploader_id") or ""
    if handle and not handle.startswith("@"): handle = ""
    return {"id": i.get("id"), "url": i.get("webpage_url") or url, "title": i.get("title") or "", "channel": i.get("channel") or i.get("uploader") or "",
            "handle": handle, "channel_url": i.get("channel_url") or i.get("uploader_url") or "", "duration": float(i.get("duration") or 0),
            "views": int(i.get("view_count") or 0), "likes": int(i.get("like_count") or 0), "age_days": round(age, 1) if age else None,
            "license": i.get("license") or "Standard YouTube License", "cc": is_cc(i), "thumb": i.get("thumbnail") or "",
            "vertical": bool(i.get("height") and i.get("width") and i["height"] > i["width"])}

def hunt(topic="", kind="memes", cc_only=True, n=18, form="shorts"):
    """-> list of candidates, best first (views per day, with a small bonus for likes).
    form: "shorts" (under 3 minutes, reshared whole) or "videos" (longer, Clipsurge finds the best moments in them)."""
    topic = (topic or "").strip()
    if topic: qs = [topic] + [f"{topic} {x}" for x in PRESETS.get(kind, [])[:2]]      # the typed topic leads every search
    else: qs = list(PRESETS.get(kind, [kind or "funny"]))
    if form == "videos": sps = [SP_CC_MED, SP_CC_LONG, SP_CC] if cc_only else [SP_MED]
    else: sps = [SP_CC_SHORT, SP_CC] if cc_only else [SP_SHORT]
    lo, hi = (MAX_LEN + 1, VIDEO_MAX) if form == "videos" else (3, MAX_LEN)
    def one(a):
        q, sp = a
        try:
            with _ydl({"extract_flat": "in_playlist", "playlistend": 40}) as y:
                return (y.extract_info(f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}&sp={sp}", download=False) or {}).get("entries") or []
        except Exception: return []
    seen, es = set(), []
    with ThreadPoolExecutor(3) as ex:          # more at once and YouTube starts refusing (HTTP 403)
        for batch in ex.map(one, [(q, sp) for q in qs for sp in sps]):
            for e in batch:
                if e.get("id") and len(e["id"]) == 11 and e["id"] not in seen and lo <= (e.get("duration") or 0) <= hi:
                    seen.add(e["id"]); es.append(e)
    es = es[: n * 2]; q = ", ".join(qs)
    with ThreadPoolExecutor(6) as ex:
        found = [d for d in ex.map(lambda e: _details(f"https://www.youtube.com/watch?v={e['id']}"), es) if d]
    found = [d for d in found if lo <= d["duration"] <= hi]
    if topic:                                  # results that never mention the topic go last
        ws = [w for w in re.findall(r"\w+", topic.lower()) if len(w) > 2]
        for d in found: d["match"] = bool(ws) and any(w in (d["title"] + " " + d["channel"]).lower() for w in ws)
    if cc_only: found = [d for d in found if d["cc"]]          # the filter is a hint; the video's own license decides
    for d in found:
        d["per_day"] = round(d["views"] / (d["age_days"] or 1), 1)
        d["rank"] = d["per_day"] * (1 + min(0.5, 10 * d["likes"] / max(1, d["views"])))
    found.sort(key=lambda d: (not d.get("match", True), -d["rank"]))
    return {"query": q, "cc_only": cc_only, "form": form, "topic": topic, "kind": kind, "items": found[:n]}

def credit_of(item):
    who = item.get("handle") or item.get("channel") or "the original creator"
    lic = "Licensed under Creative Commons Attribution (CC BY)." if item.get("cc") else "Shared with credit to the creator."
    return {"name": item.get("channel") or who, "handle": item.get("handle") or "", "url": item.get("url"), "cc": bool(item.get("cc")),
            "screen": f"Credit: {who}", "line": f"Original video by {item.get('channel') or who}"
            + (f" ({item['handle']})" if item.get("handle") and item.get("handle") != item.get("channel") else "") + f": {item.get('url')}\n{lic}"}

def start(item, project, title=None):
    """Make the whole short one clip in the project, with credit attached."""
    from . import jobs
    if not item.get("url"): raise ValueError("No video link")
    cr = credit_of(item)
    if float(item.get("duration") or 0) > MAX_LEN:          # a normal video: find its best moments, every clip carries the credit
        return jobs.create(item["url"], {"credit": cr}, project)
    return jobs.create(item["url"], {"whole": True, "credit": cr, "count": 1, "minlen": 3, "maxlen": max(5, float(item.get("duration") or 60))}, project)

def with_credit(jid, desc):
    """The upload description with the credit line, added once, whatever wrote the description."""
    try:
        from . import jobs
        cr = (jobs.load(jid).get("settings") or {}).get("credit")
    except Exception: cr = None
    if not cr: return desc
    desc = desc or ""
    if cr["url"] in desc: return desc
    return (cr["line"] + ("\n\n" + desc if desc.strip() else "")).strip()

def burn(path, text, work, log=print):
    """Write the credit on the finished clip (top left, small, on a dark pill). Any failure leaves the clip as it is."""
    from PIL import Image, ImageDraw, ImageFont
    from . import osx
    from .config import FFMPEG
    from .render import _enc, _ENV
    path = Path(path); work = Path(work)
    try:
        from .config import FFPROBE
        r = subprocess.run([FFPROBE, "-v", "error",
                            "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, env=_ENV)
        cw, ch = [int(x) for x in r.stdout.strip().split(",")[:2]]
    except Exception: cw, ch = 1080, 1920
    size = max(18, int(cw * 0.032)); f = osx.font("bold") or osx.font("regular")
    font = ImageFont.truetype(f, size) if f else ImageFont.load_default()
    d = ImageDraw.Draw(Image.new("RGBA", (10, 10))); b = d.textbbox((0, 0), text, font=font)
    pad = size // 2; w, h = b[2] - b[0] + 2 * pad, b[3] - b[1] + pad
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0)); dr = ImageDraw.Draw(im)
    dr.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=(0, 0, 0, 150))
    dr.text((pad - b[0], pad // 2 - b[1]), text, font=font, fill=(255, 255, 255, 235))
    png = work / (path.stem + "_credit.png"); im.save(png)
    tmp = path.with_name(path.stem + ".credit.mp4")
    x, y = int(cw * 0.04), int(ch * 0.045)
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(path), "-i", str(png), "-filter_complex", f"[0:v][1:v]overlay={x}:{y}:format=auto,format=yuv420p[v]",
           "-map", "[v]", "-map", "0:a?", *_enc(), "-c:a", "copy", "-movflags", "+faststart", str(tmp)]
    r = run_video(cmd, capture_output=True, text=True, env=_ENV); png.unlink(missing_ok=True)
    if r.returncode or not tmp.exists() or tmp.stat().st_size < 1000:
        tmp.unlink(missing_ok=True); log("credit text skipped: " + (r.stderr or "")[-160:].replace("\n", " ")); return False
    tmp.replace(path); return True
