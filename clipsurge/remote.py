# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Save space: for very long online videos, download only the sound, find the moments, then fetch only the few
seconds of picture each clip needs.

- The sound (about 1 GB for 10 hours) is enough for the transcript, loudness, sound events, chat and comments.
- The picture is read straight from the site's stream address: single frames for the editor and covers, and one short
  piece per clip (a few seconds of padding on each side) that is rendered like a normal source.
- Stream addresses run out after a few hours, so they are fetched again when needed."""
from .video_gpu import run_video
import json, re, shutil, subprocess, time
from pathlib import Path
from .config import FFMPEG, JOBS
from . import settings

PAD = 6.0                  # seconds of picture fetched before and after a clip
AUTO_HOURS = 2.0           # "auto" turns Save space on for online videos longer than this
AUTO_GB = 4.0              # ... or bigger than this

def mode():
    return str(settings.get()["video"].get("save_space", "auto"))

def wanted(info, duration=None, size=None):
    """Should this online video use Save space?"""
    m = mode()
    if m == "on": return True
    if m == "off": return False
    d = duration if duration is not None else float(info.get("duration") or 0)
    return d > AUTO_HOURS * 3600 or (size or 0) > AUTO_GB * 1024 ** 3

def _opts():
    import shutil as sh
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 20}
    node = sh.which("node")
    if node: o["js_runtimes"] = {"node": {"path": node}}
    return o

def video_format():
    h = int(settings.get()["video"].get("max_height", 1080))
    # streaming (HLS) first: YouTube refuses jumping into the middle of its plain download addresses (HTTP 400),
    # while an HLS playlist lets ffmpeg start at any segment, even 20 hours in
    return (f"bv*[height<={h}][protocol*=m3u8]/b[height<={h}][protocol*=m3u8]/"
            f"bv*[height<={h}]+ba/b[height<={h}]/b")

def resolve(source, info=None):
    """Stream addresses for the picture (and sound) of an online video. -> dict(v, a, headers, width, height, fps, expire)"""
    import yt_dlp
    with yt_dlp.YoutubeDL({**_opts(), "format": video_format()}) as y:
        info = y.extract_info(source, download=False) if info is None or "requested_formats" not in info and "url" not in info else info
        info = y.process_ie_result(info, download=False) if "requested_formats" not in info and not info.get("url") else info
    fs = info.get("requested_formats") or [info]
    v = next((f for f in fs if f.get("vcodec") not in (None, "none")), fs[0])
    a = next((f for f in fs if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")), None)
    exp = 0
    m = re.search(r"[?&/]expire[=/](\d+)", v.get("url", ""))
    if m: exp = int(m.group(1))
    return {"v": v["url"], "a": a["url"] if a else None, "headers": v.get("http_headers") or info.get("http_headers") or {},
            "width": int(v.get("width") or info.get("width") or 1920), "height": int(v.get("height") or info.get("height") or 1080),
            "fps": float(v.get("fps") or info.get("fps") or 30), "expire": exp or int(time.time()) + 3 * 3600,
            "size": sum(int(f.get("filesize") or f.get("filesize_approx") or 0) for f in fs)}

_REACH = {}

def reachable(source, timeout=6.0):
    """Can this computer reach the video's site right now? Cached for a minute. Some networks block YouTube; without
    this check every frame request would hang for minutes."""
    import urllib.parse, socket, ssl
    host = urllib.parse.urlparse(source or "").hostname or ""
    if not host: return True
    if host.endswith("youtu.be") or host.endswith("youtube.com"): host = "www.youtube.com"
    hit = _REACH.get(host)
    if hit and time.time() - hit[1] < 60: return hit[0]
    ok = False
    try:
        with socket.create_connection((host, 443), timeout=timeout) as raw:
            cx = ssl.create_default_context(); cx.check_hostname = False; cx.verify_mode = ssl.CERT_NONE   # only "does it answer?"; nothing is sent or trusted
            with cx.wrap_socket(raw, server_hostname=host) as s:
                s.settimeout(timeout); s.sendall(f"HEAD / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode()); ok = bool(s.recv(12))
    except Exception: ok = False
    _REACH[host] = (ok, time.time()); return ok

class Unreachable(RuntimeError): pass

def local_media(jid):
    """What can play without the internet: the sound file and the pieces fetched for rendered clips."""
    from . import jobs
    j = jobs.load(jid); d = JOBS / jid; out = {"sound": None, "pieces": []}
    if j.get("sound") and (d / j["sound"]).exists(): out["sound"] = j["sound"]
    for p in sorted((d / "pieces").glob("piece_*.mp4")) if (d / "pieces").exists() else []:
        m = re.match(r"piece_(\d+)_(\d+)\.mp4$", p.name)
        if m and p.stat().st_size > 10000: out["pieces"].append({"file": f"pieces/{p.name}", "a": int(m.group(1)) / 10, "b": int(m.group(2)) / 10})
    return out

def stream(jid, fresh=False):
    """Cached stream addresses for a Save space job, fetched again when they are about to run out."""
    from . import jobs
    f = JOBS / jid / "stream.json"
    if not fresh and f.exists():
        s = json.loads(f.read_text("utf-8"))
        if s.get("expire", 0) - time.time() > 20 * 60: return s
    src = jobs.load(jid)["source"]
    if not reachable(src):         # fail in seconds with a clear reason instead of hanging on a blocked site
        raise Unreachable("This computer cannot reach the video's site right now (it may be blocked on this network or a VPN is off). "
                          "Save space videos fetch their picture from the site, so try again when it opens.")
    s = resolve(src); f.write_text(json.dumps(s), "utf-8"); return s

def _hdr(s):
    h = s.get("headers") or {}
    return ["-headers", "".join(f"{k}: {v}\r\n" for k, v in h.items())] if h else []

def _inputs(s, t, with_audio=True):
    net = ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5", "-rw_timeout", "30000000"]
    out = [*net, *_hdr(s), "-ss", f"{max(0.0, t):.3f}", "-i", s["v"]]
    if with_audio and s.get("a"): out += [*net, *_hdr(s), "-ss", f"{max(0.0, t):.3f}", "-i", s["a"]]
    return out

def picture(jid):
    """Something ffmpeg can read frames from at the video's own times: the local file, or the stream (Save space)."""
    from . import jobs
    j = jobs.load(jid)
    if j.get("video") and (JOBS / jid / j["video"]).exists(): return str(JOBS / jid / j["video"])
    if j.get("light"): return stream(jid)["v"]
    raise FileNotFoundError("source video")

def frame(jid, t, w=960):
    """JPEG bytes of one frame (works for normal and Save space jobs)."""
    from .render import _ENV
    j = __import__("clipsurge.jobs", fromlist=["x"]).load(jid)
    if j.get("light") and not (j.get("video") and (JOBS / jid / j["video"]).exists()):
        for fresh in (False, True):
            s = stream(jid, fresh)
            r = run_video([FFMPEG, "-v", "error", *_inputs(s, t, False), "-frames:v", "1", "-vf", f"scale={min(1920, w)}:-2",
                                "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True, env=_ENV, timeout=90)
            if r.stdout: return r.stdout
        return b""
    r = run_video([FFMPEG, "-v", "error", "-ss", f"{max(0, t):.2f}", "-i", picture(jid), "-frames:v", "1",
                        "-vf", f"scale={min(1920, w)}:-2", "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True, env=_ENV)
    return r.stdout

def piece(jid, start, end, log=print, prog=None):
    """A local video file covering [start - PAD, end + PAD] of the original. -> (path, offset_seconds).
    Pieces are kept and reused (a redo that moves the edges a little needs no new download)."""
    from .render import _ENV
    j = __import__("clipsurge.jobs", fromlist=["x"]).load(jid)
    dur = float((j.get("info") or {}).get("duration") or end + PAD)
    a, b = max(0.0, start - PAD), min(dur, end + PAD)
    pd = JOBS / jid / "pieces"; pd.mkdir(exist_ok=True)
    for p in pd.glob("piece_*.mp4"):
        m = re.match(r"piece_(\d+)_(\d+)\.mp4$", p.name)
        if m and int(m.group(1)) / 10 <= a + 0.05 and int(m.group(2)) / 10 >= b - 0.05 and p.stat().st_size > 10000:
            return p, int(m.group(1)) / 10
    a10, b10 = int(a * 10), int(b * 10 + 0.999); a, b = a10 / 10, b10 / 10
    out = pd / f"piece_{a10}_{b10}.mp4"; tmp = out.with_suffix(".tmp.mp4")
    log(f"Fetching {b - a:.0f} s of picture from {int(a // 3600)}:{int(a % 3600 // 60):02d}:{int(a % 60):02d}")
    err = ""
    snd = JOBS / jid / j["sound"] if j.get("sound") and (JOBS / jid / j["sound"]).exists() else None
    shift, tries, seen = 0.0, [False, True, True], []
    while tries:
        fresh = tries.pop(0); s = stream(jid, fresh)
        # the picture comes from the site; the sound from the file already on this computer (sites often refuse
        # seeking inside their sound stream, and ffmpeg then quietly writes a silent file)
        if snd: ins = [*_inputs(s, max(0.0, a - shift), False), "-ss", f"{a:.3f}", "-i", str(snd)]; maps = ["-map", "0:v:0", "-map", "1:a:0"]
        else: ins = _inputs(s, a, True); maps = ["-map", "0:v:0", "-map", "1:a:0"] if s.get("a") else ["-map", "0:v:0", "-map", "0:a:0?"]
        # re-encoded (not copied) so the piece starts exactly at `a`; high quality, it is only a working file
        cmd = [FFMPEG, "-y", "-v", "error", *ins, "-t", f"{b - a:.3f}", *maps,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(tmp)]
        r = run_video(cmd, capture_output=True, text=True, env=_ENV, timeout=max(300, (b - a) * 20))
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 10000 and _complete(tmp, b - a):
            tmp.replace(out)
            # Measure, don't assume: seeks into a site's stream can land on the wrong frame
            try: off = sync_offset(s, out, a, b - a)
            except Exception: off = None
            if off is None: log("Picture sync: could not be checked here (the picture barely changes); kept as fetched")
            elif abs(off) >= 0.2 and snd and len(seen) < 2:     # 10 checks a second: 0.1 s is within the check's own error
                seen.append(off)
                if len(seen) == 1:                                # a one-off bad seek: the same request again usually lands right
                    log(f"Picture sync: the picture was {off:+.1f} s off the sound; fetching that part again")
                else:                                             # off again: the site shifts this spot every time, so correct the seek
                    log(f"Picture sync: off again ({off:+.1f} s); fetching it with the seek corrected")
                    shift += off
                tries.insert(0, False); continue
            elif abs(off) >= 0.2: log(f"Picture sync: still {off:+.1f} s off after two tries; kept, check this clip")
            else: log("Picture sync checked: picture and sound in step" + (" after fetching again" if seen else ""))
            return out, a
        err = (r.stderr or "")[-300:] or "the fetched part was incomplete"; tmp.unlink(missing_ok=True); time.sleep(2)
    raise RuntimeError("Could not fetch this part of the video from the site: " + err.strip())

def _gray_frames(cmd, w, h):
    from .render import _ENV
    r = run_video(cmd, capture_output=True, env=_ENV, timeout=120)
    n = len(r.stdout) // (w * h)
    import numpy as np
    return np.frombuffer(r.stdout[:n * w * h], np.uint8).reshape(n, h, w).astype(np.float32) if n else None

def sync_offset(s, piece_path, a, length, W=160):
    """How far the piece's picture is from the original at the same time, in seconds (+ = the piece runs late).
    One frame from the middle of the piece is matched against 2.4 s of the original stream around that time, read
    another way (seek 3 s early, then decode forward to the exact time), so a seek error cannot fool both sides.
    None when the picture barely changes there and the answer would be a guess."""
    import numpy as np
    k = max(1.0, min(length - 2.0, length / 2)); H = 90
    ref = _gray_frames([FFMPEG, "-v", "error", "-ss", f"{k:.3f}", "-i", str(piece_path), "-frames:v", "1", "-vf", f"scale={W}:{H}",
                        "-f", "rawvideo", "-pix_fmt", "gray", "-"], W, H)
    lead = min(3.0, a + k - 1.2)
    burst = _gray_frames([FFMPEG, "-v", "error", *_hdr(s), "-ss", f"{max(0.0, a + k - 1.2 - lead):.3f}", "-i", s["v"], "-ss", f"{lead:.3f}", "-t", "2.4",
                          "-vf", f"fps=10,scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "gray", "-"], W, H)
    if ref is None or burst is None or len(burst) < 10: return None
    d = np.array([np.mean(np.abs(f - ref[0])) for f in burst])
    best = int(np.argmin(d)); spread = float(np.median(d) - d[best])
    if spread < 2.0: return None                       # nearly identical frames all around: cannot tell
    return round(best / 10.0 - 1.2, 1)               # frame k of the piece is the original at a + k + this: the piece really starts there

def _complete(path, want):
    """Has picture and sound, and is nearly as long as asked."""
    from .config import FFPROBE
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(path)], capture_output=True, text=True)
    try: st = json.loads(r.stdout)["streams"]
    except Exception: return False
    kinds = {x.get("codec_type") for x in st}
    dur = max([float(x.get("duration") or 0) for x in st] + [0])
    return {"video", "audio"} <= kinds and dur >= want - 1.5

def shifted(tr, clip, off):
    """Transcript and clip with times moved so they match a piece that starts at `off` seconds."""
    def mv(x): return {**x, "s": x["s"] - off, "e": x["e"] - off}
    tr2 = dict(tr, words=[mv(w) for w in tr["words"]], segments=[mv(s) for s in tr.get("segments", [])])
    c2 = dict(clip, start=clip["start"] - off, end=clip["end"] - off)
    if c2.get("hook_src"): c2["hook_src"] = [round(c2["hook_src"][0] - off, 2), round(c2["hook_src"][1] - off, 2)]
    return tr2, c2

def clean(jid):
    """Delete fetched pieces (they can always be fetched again)."""
    pd = JOBS / jid / "pieces"; n = 0
    if pd.exists():
        for p in pd.iterdir():
            try: n += p.stat().st_size; p.unlink()
            except OSError: pass
    return n
