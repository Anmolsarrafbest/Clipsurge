# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Extra signals (chat replay, on-screen text), exports (SRT, OTIO), OBS, search, scheduler."""
from .video_gpu import run_video
import json, re, threading, time
from pathlib import Path
from .video_gpu import accelerated
import numpy as np
from .config import DATA, FFMPEG
from .game_signals import MENU_TEXT as OCR_MENU, PLAYER_DEFEAT
from . import settings

# ---------- signal: Twitch and Kick chat replay (sampled: how fast chat moves at each moment) ----------
TWITCH_CID = "kimne78kx3ncx6brgo4mv6wki5h1ko"          # the public web client id Twitch's own site uses
TWITCH_HASH = "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"

TWITCH_CLIP = re.compile(r"(?:clips\.twitch\.tv/(?!embed)[\w-]+|twitch\.tv/[\w-]+/clip/[\w-]+)", re.I)

def twitch_kind(url):
    """"clip" for a Twitch clip link, "vod" for a past broadcast, None for anything else."""
    u = url or ""
    if TWITCH_CLIP.search(u): return "clip"
    if re.search(r"twitch\.tv/(?:videos/|\w+/v/)\d+", u, re.I): return "vod"
    return None

def chat_site(url):
    u = (url or "").lower()
    if "youtube.com" in u or "youtu.be" in u: return "youtube"
    if re.search(r"twitch\.tv/(?:videos/|\w+/v/)\d+", u): return "twitch"
    if re.search(r"kick\.com/[\w-]+/videos/[0-9a-f-]{36}", u): return "kick"
    return None

def _getjson(url, data=None, headers=None, timeout=20):
    import urllib.request
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json", **(headers or {})})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())

def _per_second(pages, n_sec):
    """pages: [(covered_from, covered_to, [(message_id, second)])]. Messages are counted once (pages overlap), per second,
    only where some page covered that second; uncovered seconds are filled in from their neighbours."""
    seen = set(); cnt = np.zeros(n_sec); cov = np.zeros(n_sec, bool)
    for a, b, msgs in pages:
        cov[max(0, int(a)):min(n_sec, int(b) + 1)] = True
        for mid, s in msgs:
            if mid in seen or not (0 <= s < n_sec): continue
            seen.add(mid); cnt[int(s)] += 1
    if cov.sum() < 30: return None, cov
    idx = np.arange(n_sec); out = cnt.astype(float)
    out[~cov] = np.interp(idx[~cov], idx[cov], cnt[cov])
    return out, cov

def _grid(duration, rng, max_calls, min_step):
    a, b = (rng if rng else (0, duration))
    step = max(min_step, (b - a) / max_calls)
    return [a + k * step for k in range(int((b - a) / step) + 1)], step

def _twitch_pages(vid, duration, rng, log, max_calls=1500):
    from concurrent.futures import ThreadPoolExecutor
    grid, step = _grid(duration, rng, max_calls, 20.0)
    def one(off):
        body = json.dumps([{"operationName": "VideoCommentsByOffsetOrCursor", "variables": {"videoID": vid, "contentOffsetSeconds": int(off)},
                            "extensions": {"persistedQuery": {"version": 1, "sha256Hash": TWITCH_HASH}}}]).encode()
        for _ in range(3):
            try:
                r = _getjson("https://gql.twitch.tv/gql", body, {"Client-Id": TWITCH_CID, "Content-Type": "application/json"})
                e = ((r[0].get("data") or {}).get("video") or {}).get("comments") or {}
                ms = [(x["node"]["id"], int(x["node"]["contentOffsetSeconds"])) for x in e.get("edges") or []]
                if not ms: return (off, off + step, [])
                full = len(ms) >= 40 and (e.get("pageInfo") or {}).get("hasNextPage")
                lo, hi = min(s for _, s in ms), max(s for _, s in ms)
                return (max(lo, off), hi if full else off + step, ms)       # a short page: chat was quiet up to the next sample
            except Exception: time.sleep(1)
        return None
    why = _twitch_probe(vid)
    if why:                     # stop at once with the reason, instead of 1,500 requests that all fail the same way
        log("Twitch chat replay unavailable: " + why); return []
    with ThreadPoolExecutor(8) as ex: res = [r for r in ex.map(one, grid) if r]
    log(f"Twitch chat: read {len(res)} pages, every {int(step)} s")
    return res

def _twitch_probe(vid):
    """One request before the real reading. Returns None when chat replay works, else a reason a person can act on."""
    body = json.dumps([{"operationName": "VideoCommentsByOffsetOrCursor", "variables": {"videoID": vid, "contentOffsetSeconds": 0},
                        "extensions": {"persistedQuery": {"version": 1, "sha256Hash": TWITCH_HASH}}}]).encode()
    last = None
    for _ in range(2):
        try:
            r = _getjson("https://gql.twitch.tv/gql", body, {"Client-Id": TWITCH_CID, "Content-Type": "application/json"}, timeout=15)
            r0 = r[0] if isinstance(r, list) and r else (r or {})
            errs = " ".join(str(e.get("message") or e) for e in (r0.get("errors") or []))
            if "PersistedQueryNotFound" in errs or "persisted" in errs.lower():
                return "Twitch changed how its chat replay is read. Clips are still found from the sound and speech; an app update will fix chat."
            if errs: return f"Twitch refused the request ({errs[:120]})."
            v = (r0.get("data") or {}).get("video")
            if v is None: return "Twitch says this broadcast does not exist any more (past broadcasts are deleted after 7, 14 or 60 days)."
            if v.get("comments") is None: return "this broadcast has no chat replay (the streamer may have turned it off)."
            return None
        except Exception as e:
            last = e; time.sleep(1)
    return f"Twitch could not be reached ({type(last).__name__}). Check the internet connection."

def _kick_pages(url, duration, rng, log, max_calls=900):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    m = re.search(r"kick\.com/([\w-]+)/videos/([0-9a-f-]{36})", url, re.I)
    vids = _getjson(f"https://kick.com/api/v2/channels/{m.group(1)}/videos")
    v = next((x for x in vids if ((x.get("video") or {}).get("uuid") or "").lower() == m.group(2).lower()), None)
    if not v: log("Kick chat: video not in the channel's list"); return []
    t0 = datetime.fromisoformat(str(v.get("start_time") or v["created_at"]).replace(" ", "T")).replace(tzinfo=timezone.utc); ch = v["channel_id"]
    grid, step = _grid(duration, rng, max_calls, 6.0)
    def one(off):
        ts = (t0 + timedelta(seconds=off)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        for _ in range(3):
            try:
                msgs = ((_getjson(f"https://kick.com/api/v2/channels/{ch}/messages?start_time={ts}").get("data") or {}).get("messages")) or []
                ms = []
                for x in msgs:
                    s = (datetime.fromisoformat(str(x["created_at"]).replace("Z", "+00:00")) - t0).total_seconds()
                    ms.append((x.get("id"), int(s)))
                return (off, off + 5, ms)                                  # Kick answers with about 5 seconds of chat
            except Exception: time.sleep(1)
        return None
    with ThreadPoolExecutor(10) as ex: res = [r for r in ex.map(one, grid) if r]
    log(f"Kick chat: read {len(res)} moments, every {int(step)} s")
    return res

_OFFSET = re.compile(r'"videoOffsetTimeMsec":\s*"(-?\d+)"')     # yt-dlp writes it with or without a space
_PREFETCH = {}           # job folder -> thread downloading its YouTube chat in the background
_CHATPROG = {}           # job folder -> share of the chat read so far (parallel reader)

def _yt_id(url):
    m = re.search(r"(?:v=|youtu\.be/|/live/|/shorts/)([\w-]{11})", url)
    return m.group(1) if m else None

def _yt_chat_download(url, jobdir, duration=None, sections=None):
    """Parallel sections first (minutes instead of hours on long streams); yt-dlp's one-page-at-a-time reader if that fails."""
    vid = _yt_id(url)
    if vid and (duration or sections):
        try:
            from . import ytchat
            key = str(jobdir)
            if ytchat.download(vid, duration or 0, Path(jobdir) / "chat.live_chat.json", log=lambda *_: None,
                               prog=lambda f: _CHATPROG.__setitem__(key, f), sections=sections):
                return
        except Exception:
            pass
    if sections: return                       # "around moments" only makes sense with the parallel reader
    import yt_dlp
    with yt_dlp.YoutubeDL({"skip_download": True, "writesubtitles": True, "quiet": True, "no_warnings": True,
                           "subtitleslangs": ["live_chat"], "outtmpl": str(Path(jobdir) / "chat")}) as y:
        y.download([url])

def _prefetch_pages(url, jobdir, duration, site):
    """Twitch / Kick: read the chat pages in the background and keep them for the moment search."""
    log = lambda *_: None
    if site == "twitch": pages = _twitch_pages(re.search(r"(\d{6,})", url.split("twitch.tv", 1)[1]).group(1), duration, None, log)
    else: pages = _kick_pages(url, duration, None, log)
    if pages: (Path(jobdir) / f"chat_{site}_pages.json").write_text(json.dumps([list(p) for p in pages]), "utf-8")

def prefetch_chat(url, jobdir, duration=None, sections=None):
    """Start fetching the chat replay right away, so it downloads while the sound downloads and is transcribed."""
    key = str(jobdir); site = chat_site(url)
    if site in ("twitch", "kick"):
        if key in _PREFETCH or (Path(jobdir) / f"chat_{site}_pages.json").exists(): return
        if not duration:
            try:
                import yt_dlp
                with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
                    duration = float(y.extract_info(url, download=False, process=False).get("duration") or 0) or None
            except Exception: duration = None
        if not duration: return
        Path(jobdir).mkdir(parents=True, exist_ok=True)
        th = threading.Thread(target=lambda: _safe(_prefetch_pages, url, jobdir, duration, site), daemon=True)
        _PREFETCH[key] = th; th.start(); return
    if site != "youtube" or key in _PREFETCH or next(Path(jobdir).glob("chat*.live_chat.json"), None): return
    if duration is None and sections is None:
        try:
            import yt_dlp
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
                duration = float(y.extract_info(url, download=False, process=False).get("duration") or 0) or None
        except Exception: duration = None
    th = threading.Thread(target=lambda: _safe(_yt_chat_download, url, jobdir, duration, sections), daemon=True)
    _PREFETCH[key] = th; th.start()

def loud_sections(energy, duration, n=40, pad=300, gap=600):
    """Stretches of +-pad seconds around the n loudest moments (each judged against the half hour around it, at least
    gap seconds apart), merged where they touch. For reading chat only where something is likely happening."""
    from .analyze import _local_z
    z = _local_z(np.convolve(np.asarray(energy, float), np.ones(15) / 15, "same")); picks = []
    for t in np.argsort(-z):
        if all(abs(int(t) - p) >= gap for p in picks): picks.append(int(t))
        if len(picks) >= n: break
    out = []
    for t in sorted(picks):
        a, b = max(0, t - pad), min(int(duration), t + pad)
        if out and a <= out[-1][1]: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return [(int(a), int(b)) for a, b in out]

def _safe(fn, *a):
    try: fn(*a)
    except Exception: pass

def _chat_reached(jobdir):
    """Latest chat time (seconds) in the file being downloaded."""
    f = next(iter(sorted(Path(jobdir).glob("chat*.live_chat.json*"), key=lambda p: -p.stat().st_mtime)), None)
    if not f: return 0.0
    try:
        with open(f, "rb") as h:
            h.seek(max(0, f.stat().st_size - 400_000)); tail = h.read().decode("utf-8", "ignore")
        v = [int(x) for x in _OFFSET.findall(tail)]
        return max(v) / 1000 if v else 0.0
    except OSError: return 0.0

def chat_signal(url, jobdir, duration, log, rng=None, prog=None):
    if twitch_kind(url) == "clip":
        log("Twitch clip: chat replay is only read for full broadcasts, not for clips"); return None
    site = chat_site(url)
    if site in ("twitch", "kick"):
        try:
            th = _PREFETCH.get(str(jobdir))                   # already being read since the job started?
            while th is not None and th.is_alive():
                if prog: prog(None, "Reading the chat (started with the download)")
                th.join(5)
            _PREFETCH.pop(str(jobdir), None)
            cf = Path(jobdir) / f"chat_{site}_pages.json"
            if cf.exists() and not rng:
                pages = [tuple(p) for p in json.loads(cf.read_text("utf-8"))]; log(f"{site.title()} chat: {len(pages)} pages read while the video downloaded")
            elif site == "twitch": pages = _twitch_pages(re.search(r"(\d{6,})", url.split("twitch.tv", 1)[1]).group(1), duration, rng, log)
            else: pages = _kick_pages(url, duration, rng, log)
            if not pages or sum(len(m) for _, _, m in pages) < 20: log(f"No {site.title()} chat replay (too few messages)"); return None
            d, cov = _per_second(pages, int(duration) + 2)
            if d is None: return None
            sm = np.convolve(d, np.ones(5) / 5, "same")
            Path(jobdir).mkdir(exist_ok=True, parents=True); np.save(Path(jobdir) / f"chat_{site}.npy", sm)
            mu, sd = sm[cov].mean(), sm[cov].std() + 1e-6               # normal level = the part that was read
            z = (sm - mu) / sd; z[~cov] = np.minimum(z[~cov], 0.0)       # never invent a spike where nothing was read
            log(f"{site.title()} chat: {int(d[cov].sum())} messages in the part read")
            return z
        except Exception as e:
            log(f"No {site.title()} chat replay ({type(e).__name__})"); return None
    if site != "youtube":
        return None
    try:
        from .progress import fmt_time
        th = _PREFETCH.get(str(jobdir))
        if th is None and not next(Path(jobdir).glob("chat*.live_chat.json"), None):
            prefetch_chat(url, jobdir); th = _PREFETCH.get(str(jobdir))
        while th is not None and th.is_alive():      # show how far the chat download has got
            f = _CHATPROG.get(str(jobdir))
            if f is None: f = _chat_reached(jobdir) / max(1.0, duration)
            if prog: prog(min(0.99, f), f"Chat read: {int(min(0.99, f) * 100)}% of {fmt_time(duration)}")
            th.join(5)
        _PREFETCH.pop(str(jobdir), None); _CHATPROG.pop(str(jobdir), None)
        f = next(Path(jobdir).glob("chat*.live_chat.json"), None)
        if not f:
            return None
        sig = np.zeros(int(duration) + 2); cov = None
        sf = Path(jobdir) / "chat_sections.json"
        if sf.exists():                                              # only parts of the chat were read
            cov = np.zeros(len(sig), bool)
            for a, b in json.loads(sf.read_text("utf-8")): cov[int(a):int(b)] = True
        with open(f, encoding="utf-8", errors="ignore") as h:       # line by line: the file can be gigabytes
            for line in h:
                m = _OFFSET.search(line)
                if m and 0 <= int(m.group(1)) / 1000 < len(sig):
                    sig[int(int(m.group(1)) / 1000)] += 1
        if sig.sum() < 20:
            return None
        k = np.ones(5) / 5
        sm = np.convolve(sig, k, "same")
        log(f"Chat replay: {int(sig.sum())} messages")
        if cov is not None and cov.any():                  # normal level = the parts read; never a spike where nothing was read
            z = (sm - sm[cov].mean()) / (sm[cov].std() + 1e-6); z[~cov] = np.minimum(z[~cov], 0.0); return z
        return (sm - sm.mean()) / (sm.std() + 1e-6)
    except Exception as e:
        log(f"No chat replay ({type(e).__name__})")
        return None

# ---------- signal: times viewers wrote in comments ("7:35 😂") ----------
_TS = re.compile(r"(?<![\d:.])(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)(?![\d:])")

def comment_times(comments, duration):
    """[(second, weight)] from comment texts. [(text, likes)]. Comments listing many times (chapter lists) are ignored."""
    out = []
    for text, likes in comments:
        hits = []
        for m in _TS.finditer(text or ""):
            h, mi, s = int(m.group(1) or 0), int(m.group(2)), int(m.group(3)); t = h * 3600 + mi * 60 + s
            if 0 < t < duration: hits.append(t)
        if 0 < len(hits) <= 3:
            out += [(t, 1.0 + float(np.log1p(max(0, likes)))) for t in hits]
    return out

def comment_signal(url, duration, log, min_hits=6):
    """What viewers point at. People write the time of the part they liked, so peaks of timestamps in comments mark moments.
    Reads the top comments of the video page (no sign in, no API quota). Returns a score per second or None."""
    from . import insights
    vid = insights.vid_of(url or "")
    if not vid: return None
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "no_warnings": True, "getcomments": True, "socket_timeout": 20,
                               "extractor_args": {"youtube": {"max_comments": ["400", "all", "0", "0"], "comment_sort": ["top"]}}}) as y:
            info = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
        com = [(c.get("text") or "", int(c.get("like_count") or 0)) for c in (info.get("comments") or [])]
    except Exception as e:
        log(f"No viewer comments ({type(e).__name__})"); return None
    if not com: log("No viewer comments (comments are off)"); return None
    hits = comment_times(com, duration)
    if len(hits) < min_hits: log(f"Viewer comments: only {len(hits)} timestamps, not enough to use"); return None
    sig = np.zeros(int(duration) + 2)
    for t, w in hits:                                        # people write the start of the part: the moment itself follows
        a, b = max(0, int(t) - 3), min(len(sig), int(t) + 12); sig[a:b] += w
    sm = np.convolve(sig, np.ones(5) / 5, "same")
    log(f"Viewer comments: {len(hits)} timestamps from {len(com)} comments")
    z = (sm - sm.mean()) / (sm.std() + 1e-6)
    return 0.7 * np.clip(z, 0, 3.0)

# ---------- signal: on-screen text (OCR) for gaming moments ----------
OCR_HITS = re.compile(r"(kill|elimin|victory|winner|you win|ace|clutch|headshot|knock|"
                      r"defeat|wasted|level up|champion|double|triple|quad|penta|mvp|"
                      r"round won|match point|first blood|boss)", re.I)
OCR_KILL = re.compile(
    r"\b(?:kills?|elimination|eliminated|knocked(?: down)?|downed|headshot|squad wipe|"
    r"ace|clutch|(?:double|triple|quad|penta) kill|first blood|victory|winner|you win|"
    r"extracted|mission complete(?:d)?|boss defeated|challenge completed|"
    r"wasted|mvp|round won|match point)\b", re.I,
)
OCR_DAMAGE = re.compile(r"(?:\b[1-9]\d{4,}\b|(?:crit|critical|dmg|damage)\s*[:+]?\s*\d{3,})", re.I)

def classify_ocr_lines(res, frame_h=540):
    """Classify RapidOCR results [(box, text, conf), ...] into (kill, damage, story, menu, tags)."""
    if not res:
        return False, False, False, False, []
    kill = dmg = story = False
    lines = [item[1] for item in res if item and len(item) >= 2 and item[1]]
    menu = any(OCR_MENU.search(line) for line in lines)
    defeat = any(PLAYER_DEFEAT.search(line) for line in lines)
    tags = []
    for item in res:
        if not item or len(item) < 2:
            continue
        box, txt = item[0], str(item[1] or "").strip()
        if not txt:
            continue
        if not menu and not defeat and OCR_KILL.search(txt):
            kill = True
            m = OCR_KILL.search(txt)
            if m and len(tags) < 3: tags.append(m.group(0).lower())
        if not menu and OCR_DAMAGE.search(txt):
            dmg = True
            m = OCR_DAMAGE.search(txt)
            if m and len(tags) < 3: tags.append(f"{m.group(0)} dmg")
        # Subtitle / dialogue in lower third (not a menu line)
        if not menu and len(txt.split()) >= 3:
            try:
                yc = sum(p[1] for p in box) / max(1, len(box))
            except Exception:
                yc = 0
            if yc >= 0.65 * frame_h:
                story = True
    if story and "dialogue" not in tags and len(tags) < 3:
        tags.append("dialogue")
    if menu and not kill and not dmg and "menu" not in tags:
        tags.append("menu")
    return kill, dmg, story, menu, tags

def _grab(video, t, w=640):
    """One frame at time t via a fast keyframe seek (OpenCV seeks are ~2.7 s/frame on AV1)."""
    import subprocess
    from .render import _ENV
    r = run_video([FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", f"scale={w}:-2", "-f", "image2pipe", "-vcodec", "bmp", "-"],
                       capture_output=True, env=_ENV)
    return r.stdout

def _should_ocr_frame(t, last_ocr_t, active_mask, menu_mask, base_step=5.0, dense_step=1.5):
    """Decide whether to run RapidOCR on this frame: skip menus, dense on active moments, wide baseline otherwise."""
    sec = int(t)
    if menu_mask is not None and 0 <= sec < len(menu_mask) and menu_mask[sec] > 0.5:
        return False
    is_active = bool(active_mask is not None and 0 <= sec < len(active_mask) and active_mask[sec])
    need_step = dense_step if is_active else base_step
    return (t - last_ocr_t) >= need_step - 0.05

@accelerated
def ocr_events(video, duration, log, energy=None, step=1.5, prog=None, workers=4, sig=None):
    """Stream the full video in one FFmpeg pipe (no loudness gate) with adaptive sampling:
    skips static/menu frames, samples densely (~1.5s) around flashes/cutscenes/sound/energy peaks,
    and uses a wider baseline (~5-6s) on calm gameplay."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        return None
    import subprocess
    from .render import _ENV
    dur = float(duration or 0)
    if dur <= 0:
        return None
    base_step = 6.0 if dur > 3600 else 5.0
    dense_step = max(1.5, float(step))
    fps = 1.0 / dense_step
    w, h = 800, 450
    n = int(dur) + 2

    sig = sig or {}
    menu_mask = sig.get("menu")
    active_mask = np.zeros(n, dtype=bool)
    for k, thr in (("flash", 0.25), ("cutscene", 0.25), ("sound", 0.30)):
        arr = sig.get(k)
        if arr is not None and len(arr):
            m = min(n, len(arr))
            active_mask[:m] |= (np.asarray(arr[:m]) > thr)
    if energy is not None and len(energy) > 10:
        thr = np.percentile(energy, 75)
        m = min(n, len(energy))
        active_mask[:m] |= (np.asarray(energy[:m]) >= thr)
    if active_mask.any():
        # Dilate active windows by +-2s so pre/post-event banners are caught
        k = np.ones(5, dtype=int)
        active_mask = np.convolve(active_mask.astype(int), k, "same") > 0

    est_frames = max(1, int(dur * fps))
    log(f"Scanning full video on-screen text (adaptive {dense_step:.1f}s active / {base_step:.0f}s calm, {w}x{h})")
    engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    kill_s = np.zeros(n, dtype=np.float32)
    dmg_s = np.zeros(n, dtype=np.float32)
    story_s = np.zeros(n, dtype=np.float32)
    menu_s = np.zeros(n, dtype=np.float32)
    tags_by_sec = {}

    from .workload import watched_ffmpeg
    command = [FFMPEG, "-v", "error", "-nostdin", "-i", str(video), "-an",
               "-vf", f"fps={fps:.4f},scale={w}:{h}:flags=bilinear,format=bgr24",
               "-f", "rawvideo", "-"]
    fs = w * h * 3
    prev_small = None
    last_menu = False
    last_ocr_t = -99.0
    hits = done = 0
    idx = 0
    with watched_ffmpeg(command, "On-screen text scan", stderr=subprocess.DEVNULL, env=_ENV,
                        **__import__('clipsurge.osx', fromlist=['bg']).bg()) as (process, advance):
        while buf := process.stdout.read(fs):
            if len(buf) != fs:
                raise RuntimeError("Incomplete OCR frame")
            advance()
            t = idx * dense_step
            idx += 1
            sec = min(n - 1, int(t))
            if not _should_ocr_frame(t, last_ocr_t, active_mask, menu_mask, base_step=base_step, dense_step=dense_step):
                continue
            fr = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
            small = fr[::10, ::10, 1].astype(np.float32)
            if prev_small is not None and float(np.abs(small - prev_small).mean()) < 1.2:
                if last_menu and sec < n:
                    menu_s[sec] += 0.7
                continue
            prev_small = small
            last_ocr_t = t
            result, _ = engine(fr)
            kill, damage, story, last_menu, tags = classify_ocr_lines(result, frame_h=h)
            if kill:
                kill_s[sec] += 1.0
                hits += 1
            if damage:
                dmg_s[sec] += 1.0
                hits += 1
            if story:
                story_s[sec] += 0.6
            if last_menu and not kill and not damage:
                menu_s[sec] += 1.0
            if tags:
                tags_by_sec.setdefault(sec, []).extend(tags)
            done += 1
            if prog:
                prog(min(1.0, idx / est_frames), f"{done} frames read, {hits} action hits")
    if process.returncode:
        log("On-screen text scan failed during video decoding")
        return None
    if not done:
        return None

    def _sm(a, k=5):
        return np.convolve(a, np.ones(k) / k * 2.5, "same") if a.any() else a

    kill_sm, dmg_sm, story_sm, menu_sm = _sm(kill_s, 7), _sm(dmg_s, 5), _sm(story_s, 7), _sm(menu_s, 5)
    combined = np.maximum(0.0, kill_sm * 1.4 + dmg_sm * 1.1 + story_sm * 0.5 - menu_sm * 0.8)
    log(f"On-screen text hits: {hits} action ({int(kill_s.sum())} kill/banner, {int(dmg_s.sum())} big damage, {int(story_s.sum() / 0.6)} dialogue)")
    return {"kill": kill_sm, "damage": dmg_sm, "story": story_sm, "menu": menu_sm,
            "combined": combined if combined.any() else None, "tags": tags_by_sec}

def ocr_signal(video, duration, log, energy=None, step=3.0, prog=None, workers=4):
    """Backward-compatible wrapper returning the combined per-second OCR signal."""
    ev = ocr_events(video, duration, log, energy=energy, step=min(step, 2.0), prog=prog, workers=workers)
    return ev["combined"] if ev else None

# ---------- exports ----------
def _srt_time(t):
    t = max(0, t)
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(t % 1 * 1000):03d}"

def write_srt(path, words, start, end, censor_on=False):
    ws = [w for w in words if w["s"] >= start - 0.05 and w["e"] <= end + 0.3]
    out = []; starts = []
    for i in range(len(ws)):                    # 4 words a line, and a new line after a pause longer than 1 s
        if i == 0 or i - starts[-1] >= 4 or ws[i]["s"] - ws[i - 1]["e"] > 1.0: starts.append(i)
    for n, (g, g2) in enumerate(zip(starts, starts[1:] + [len(ws)]), 1):
        grp = ws[g:g2]
        out.append(f"{n}\n{_srt_time(grp[0]['s'] - start)} --> {_srt_time(grp[-1]['e'] - start)}\n"
                   + " ".join(__import__("clipsurge.censor", fromlist=["x"]).mask_word(w["w"]) if censor_on else w["w"] for w in grp) + "\n")
    Path(path).write_text("\n".join(out), "utf-8")

def write_otio(job, jobdir):
    """Timeline of the picked moments over the source video. Opens in OpenCut-compatible
    and other editors that read OpenTimelineIO (and CMX EDL)."""
    import opentimelineio as otio
    fps = 30.0
    if not job.get("video"): return None          # Save space: there is no full video file to point the timeline at
    video = (Path(jobdir) / job["video"]).resolve()
    tl = otio.schema.Timeline(name=job["title"] or "Clipsurge")
    tr = otio.schema.Track(name="Clipsurge moments", kind=otio.schema.TrackKind.Video)
    for c in job["clips"]:
        if not c.get("approved"):
            continue
        ref = otio.schema.ExternalReference(target_url=video.as_uri())
        cl = otio.schema.Clip(name=c["title"] or f"clip {c['id']}", media_reference=ref,
            source_range=otio.opentime.TimeRange(otio.opentime.RationalTime(c["start"] * fps, fps),
                                                 otio.opentime.RationalTime((c["end"] - c["start"]) * fps, fps)))
        cl.metadata["clipsurge"] = {"score": c["score"], "tags": c.get("tags", [])}
        tr.append(cl)
    tl.tracks.append(tr)
    p = Path(jobdir) / "timeline.otio"
    otio.adapters.write_to_file(tl, str(p))
    try:
        otio.adapters.write_to_file(tl, str(Path(jobdir) / "timeline.edl"), adapter_name="cmx_3600")
    except Exception:
        pass
    return p

# ---------- OBS recording (obs-websocket v5) ----------
def _obs():
    import obsws_python as obs
    c = settings.get()["obs"]
    return obs.ReqClient(host=c["host"], port=int(c["port"]), password=c["password"], timeout=5)

def obs_start():
    _obs().start_record()

def obs_stop():
    """Stops recording and returns the saved file path."""
    r = _obs().stop_record()
    return r.output_path

# ---------- find moments by typing what you want ----------
STOP = set("the a an and or of to in on is it that this for with as at by be are was were i you he she we they my your".split())

def search(tr, q, minlen=20, maxlen=55, k=6):
    from . import llm
    terms = {w for w in re.findall(r"[a-z0-9']+", q.lower()) if w not in STOP}
    ex = llm.chat_json("Reply ONLY with a JSON array of up to 10 synonyms or related words.", q, role="search")
    if isinstance(ex, list):
        terms |= {str(w).lower() for w in ex}
    segs = tr["segments"]
    hits = []
    for i, s in enumerate(segs):
        toks = re.findall(r"[a-z0-9']+", s["text"].lower())
        sc = sum(1 for t in toks if t in terms)
        if sc:
            hits.append((sc / (len(toks) ** 0.3 + 1), i))
    out, used = [], []
    for sc, i in sorted(hits, reverse=True):
        a = b = i
        while segs[b]["e"] - segs[a]["s"] < minlen and (b + 1 < len(segs) or a > 0):
            if b + 1 < len(segs): b += 1
            elif a > 0: a -= 1
            if segs[b]["e"] - segs[a]["s"] > maxlen: break
        s, e = segs[a]["s"], segs[b]["e"]
        if any(min(e, u[1]) - max(s, u[0]) > 0 for u in used):
            continue
        used.append((s, e))
        out.append({"start": round(s, 2), "end": round(e, 2), "score": round(sc * 20),
                    "text": " ".join(x["text"] for x in segs[a:b + 1])[:300]})
        if len(out) >= k:
            break
    return out

# ---------- scheduler ----------
SCHED = DATA / "schedule.json"
DAILY_MAX = 6          # YouTube's API gives a new app 10,000 units a day and one upload costs 1,600: about 6 uploads (other features share that budget)
MIN_GAP = 15 * 60      # seconds between two uploads, so a pile of overdue clips does not go up in one burst
_slock = threading.Lock()

def sched_list():
    return json.loads(SCHED.read_text("utf-8")) if SCHED.exists() else []

def sched_save(items):
    with _slock:
        SCHED.write_text(json.dumps(items, indent=1), "utf-8")

def day_count(items, ts, skip=None):
    d = time.strftime("%Y%m%d", time.localtime(ts))
    return sum(1 for i in items if i.get("id") != skip and i["state"] != "error" and time.strftime("%Y%m%d", time.localtime(i["when"])) == d)

def sched_add(jid, cid, when_ts, platform="youtube"):
    import uuid
    items = sched_list()
    if day_count(items, when_ts) >= DAILY_MAX:
        raise ValueError(f"That day already has {DAILY_MAX} uploads, the most Clipsurge schedules for one day (YouTube's daily upload allowance). Pick another day.")
    if any(i["job"] == jid and i["clip"] == cid and i["state"] in ("waiting", "uploading") for i in items):
        raise ValueError("This clip is already scheduled. Cancel that one first or change its time.")
    it = {"id": uuid.uuid4().hex[:10], "job": jid, "clip": cid, "when": when_ts, "platform": platform, "state": "waiting", "added": time.time()}
    items.append(it); sched_save(items); return it

def sched_ensure_ids(items):
    import uuid
    for i in items:
        if not i.get("id"): i["id"] = uuid.uuid4().hex[:10]
    return items

_SCHED_STOP = set()

def sched_cancel(sid):
    items = sched_ensure_ids(sched_list()); it = next((i for i in items if i["id"] == sid), None)
    if not it: raise KeyError(sid)
    if it["state"] == "uploading": _SCHED_STOP.add(sid); return     # stopped before the last piece: nothing is published
    items.remove(it); sched_save(items)

def sched_move(sid, when_ts):
    items = sched_ensure_ids(sched_list()); it = next((i for i in items if i["id"] == sid), None)
    if not it: raise KeyError(sid)
    if it["state"] == "uploading": raise ValueError("It is uploading right now")
    if day_count(items, when_ts, skip=sid) >= DAILY_MAX: raise ValueError(f"That day already has {DAILY_MAX} uploads. Pick another day.")
    it.update(when=when_ts, state="waiting"); it.pop("error", None); sched_save(items); return it

def sched_hold(items, now=None):
    """None when the next upload may start, else why it must wait: 'limit' (DAILY_MAX in the last 24 h) or 'gap' (MIN_GAP since the last one)."""
    now = now or time.time(); tried = [x["tried_at"] for x in items if x.get("tried_at")]
    if len([t for t in tried if now - t < 86400]) >= DAILY_MAX: return "limit"
    if tried and now - max(tried) < MIN_GAP: return "gap"
    return None

def sched_loop():
    from . import jobs, youtube
    from .config import JOBS
    try:                                                    # an upload cut short by a restart may or may not have gone through: do not repeat it blindly
        items = sched_ensure_ids(sched_list())
        for i in items:
            if i["state"] == "uploading": i["state"] = "error"; i["error"] = "Clipsurge was closed during this upload. Check your YouTube channel, then press Try again."
        sched_save(items)
    except Exception: pass
    while True:
        try:
            items, changed = sched_ensure_ids(sched_list()), False
            for it in sorted(items, key=lambda x: x["when"]):
                if it["state"] == "waiting" and it["when"] <= time.time():
                    hold = sched_hold(items)
                    if hold:
                        if it.get("note") != hold: it["note"] = hold; changed = True
                        continue
                    it.pop("note", None); it["tried_at"] = time.time()
                    it["state"] = "uploading"; sched_save(items)
                    try:
                        job = jobs.load(it["job"])
                        c = next(c for c in job["clips"] if c["id"] == it["clip"])
                        def stop_check(f, sid=it["id"]):
                            if sid in _SCHED_STOP: raise InterruptedError("cancelled")
                        from . import reshare
                        url = youtube.upload(JOBS / it["job"] / c["file"], c["title"],
                                             reshare.with_credit(it["job"], " ".join(c.get("tags", []))), c.get("tags"), settings.get()["youtube"]["privacy"], prog=stop_check)
                        def setu(j, url=url, cid=it["clip"]):
                            next(x for x in j["clips"] if x["id"] == cid)["youtube"] = url
                        jobs.update(it["job"], setu)
                        it["state"] = "done"; it["url"] = url
                    except InterruptedError:
                        _SCHED_STOP.discard(it["id"]); items.remove(it)      # cancelled by the user: off the schedule
                    except Exception as e:
                        it["state"] = "error"; it["error"] = f"{type(e).__name__}: {e}"
                    changed = True
            if changed: sched_save(items)
        except Exception:
            pass
        time.sleep(30)
