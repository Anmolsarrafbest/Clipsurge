# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Long-form outputs for a whole video: YouTube chapters (from the talking points) and a best-of video made from the
kept clips, in the original wide frame, joined with short fades."""
from .video_gpu import run_video
import json, re, subprocess, threading, time
from . import jobs, outline
from .config import FFMPEG, FFPROBE

_state = {}; _lock = threading.Lock()

def stamp(t):
    t = int(round(max(0, t))); h, m, s = t // 3600, t % 3600 // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

def chapter_list(points, duration, min_len=10.0):
    """Talking points -> [(start, title)] that YouTube accepts: starts at 0:00, rising, each at least 10 s, 3 or more."""
    pts = sorted((p for p in points if p.get("title")), key=lambda p: p["start"])
    out = []
    for p in pts:
        t = float(p["start"]); title = re.sub(r"\s+", " ", str(p["title"])).strip()[:80]
        if not out: out.append([0.0, title]); continue
        if t - out[-1][0] < min_len or duration - t < min_len:          # too close: keep the more important title
            continue
        out.append([t, title])
    return [(round(a, 1), b) for a, b in out] if len(out) >= 3 else []

def chapters(jid, lang="en"):
    """Chapter text for the video description, or the talking-points status while they are being made."""
    st = outline.status(jid, lang, True)
    if st.get("state") != "done": return {"state": st.get("state"), "pct": st.get("pct"), "note": st.get("note"), "error": st.get("error")}
    ch = chapter_list(st.get("points") or [], float(st.get("duration") or 0))
    if not ch: return {"state": "done", "chapters": [], "text": "", "message": "This video has fewer than 3 clear parts, so YouTube would not show chapters."}
    return {"state": "done", "chapters": [{"t": a, "title": b} for a, b in ch], "text": "\n".join(f"{stamp(a)} {b}" for a, b in ch)}

# ---------------------------------------------------------------- best-of video
def _has_audio(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(r.stdout.strip())

def bestof_plan(job, order="time", max_secs=600, ids=None):
    cl = [c for c in job["clips"] if c.get("approved", True) and (ids is None or c["id"] in ids)]
    cl = sorted(cl, key=(lambda c: c["start"]) if order == "time" else (lambda c: -(c.get("score") or 0)))
    out, total = [], 0.0
    for c in cl:
        d = float(c["end"]) - float(c["start"])
        if total + d > max_secs and out: continue
        out.append(c); total += d
    # overlapping clips would show the same lines twice: join them into one part
    out.sort(key=lambda c: c["start"]); merged = []
    for c in out:
        if merged and float(c["start"]) <= merged[-1]["end"] + 1.0:
            m = merged[-1]; m["end"] = max(m["end"], float(c["end"])); m["ids"].append(c["id"])
            if (c.get("score") or 0) > m["score"]: m["score"], m["title"] = c.get("score") or 0, c.get("title")
        else: merged.append({"start": float(c["start"]), "end": float(c["end"]), "ids": [c["id"]], "score": c.get("score") or 0, "title": c.get("title")})
    if order != "time": merged.sort(key=lambda m: -m["score"])
    return merged

def _run_bestof(jid, order, max_secs, ids):
    st = _state[jid]
    try:
        from .render import _enc
        job = jobs.load(jid); jd = jobs.JOBS / jid
        if not job.get("video"): raise RuntimeError("This video was added with Save space, so only the sound is on this computer. Add it again with Save space off to make a best-of video.")
        video = jd / job["video"]
        parts = bestof_plan(job, order, max_secs, ids)
        if len(parts) < 2: raise RuntimeError("Keep at least 2 clips that do not overlap first.")
        w, h = job["info"]["width"], job["info"]["height"]
        if h > 1080: w, h = int(w * 1080 / h) // 2 * 2, 1080
        has_a = _has_audio(video); fade = 0.35; tmp = jd / "bestof_parts"; tmp.mkdir(exist_ok=True)
        files, chap, t = [], [], 0.0
        for k, c in enumerate(parts):
            st.update(pct=round(0.9 * k / len(parts), 3), note=f"Cutting part {k + 1} of {len(parts)}")
            a, b = float(c["start"]), float(c["end"]); d = b - a; f = tmp / f"p{k:03d}.mp4"
            vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,fade=t=in:d={fade},fade=t=out:st={d - fade:.3f}:d={fade}"
            cmd = [FFMPEG, "-y", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", str(video)]
            if not has_a: cmd += ["-f", "lavfi", "-t", f"{d:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            cmd += ["-vf", vf, "-af" if has_a else "-filter:a", f"aresample=48000,afade=t=in:d={fade},afade=t=out:st={d - fade:.3f}:d={fade}",
                    "-map", "0:v", "-map", "0:a" if has_a else "1:a"] + _enc() + ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(f)]
            r = run_video(cmd, capture_output=True, text=True)
            if r.returncode: raise RuntimeError("ffmpeg: " + r.stderr.strip()[-200:])
            files.append(f); chap.append((t, c.get("title") or f"Clip {c['ids'][0]}")); t += d
        st.update(pct=0.93, note="Joining the parts")
        lst = tmp / "list.txt"; lst.write_text("".join(f"file '{f.name}'\n" for f in files), "utf-8")
        out = jd / "bestof.mp4"
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "-movflags", "+faststart", str(out)],
                           capture_output=True, text=True, cwd=tmp)
        if r.returncode: raise RuntimeError("ffmpeg: " + r.stderr.strip()[-200:])
        for f in files: f.unlink(missing_ok=True)
        lst.unlink(missing_ok=True)
        try: tmp.rmdir()
        except OSError: pass
        ch = [(a, re.sub(r"\s+", " ", b).strip()[:80]) for a, b in chap]
        if ch and len(ch) >= 3 and all(y[0] - x[0] >= 10 for x, y in zip(ch, ch[1:])): text = "\n".join(f"{stamp(a)} {b}" for a, b in ch)
        else: text = ""
        info = {"file": "bestof.mp4", "secs": round(t, 1), "clips": [i for c in parts for i in c["ids"]], "parts": len(parts), "order": order, "chapters": text, "made": int(time.time())}
        jobs.update(jid, lambda j: j.update(bestof=info))
        st.update(state="done", pct=1.0, note="", **info)
    except Exception as e:
        st.update(state="error", error=str(e)[:200] if isinstance(e, RuntimeError) else f"{type(e).__name__}: {str(e)[:160]}")

def bestof(jid, order="time", max_secs=600, ids=None):
    with _lock:
        st = _state.get(jid)
        if st and st["state"] == "running": return dict(st)
        if jobs.load(jid)["state"] in ("running", "queued"): raise ValueError("Wait for the video to finish first")
        st = _state[jid] = {"state": "running", "pct": 0.0, "note": "Starting", "error": ""}
        threading.Thread(target=_run_bestof, args=(jid, order, max_secs, ids), daemon=True, name="bestof").start()
        return dict(st)

def bestof_status(jid):
    st = _state.get(jid)
    if st: return dict(st)
    b = jobs.load(jid).get("bestof")
    return {"state": "done", **b} if b and (jobs.JOBS / jid / b["file"]).exists() else {"state": "none"}
