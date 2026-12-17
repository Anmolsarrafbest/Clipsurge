# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Job runner: one job at a time (GPU). State lives in job.json; live progress in memory."""
import json, os, shutil, threading, time, traceback, uuid
import numpy as np
from concurrent.futures import ThreadPoolExecutor
from .config import JOBS
from . import analyze, render, extras, settings, llm, projects, learn, censor
from .progress import Tracker, Cancelled

_pool = ThreadPoolExecutor(max_workers=1)
_lock = threading.RLock()
PROG = {}   # job id -> Tracker
STAGES = ["Get video", "Transcribe", "Find moments", "Crop + captions", "Export"]
WEIGHTS = [20, 25, 15, 35, 5]   # share of the overall progress bar

def _path(jid): return JOBS / jid / "job.json"

def save(job):
    with _lock:
        p = _path(job["id"]); tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, indent=1), "utf-8")
        for k in range(40):             # Windows refuses the swap while another thread or a scanner has the file open
            try: os.replace(tmp, p); break
            except PermissionError:
                if k == 39: raise
                time.sleep(0.05)

def load(jid):
    with _lock:
        return json.loads(_path(jid).read_text("utf-8"))

def update(jid, fn):
    """Atomic read-modify-write so the worker and the web server never overwrite each other."""
    with _lock:
        job = load(jid); fn(job); save(job); return job

def public(job):
    T = PROG.get(job["id"])
    snap = T.snapshot() if T else {"sp": 0, "note": "", "detail": "", "subs": [], "idle": 0, "clips": {}}
    st = job.get("stage", 0)
    if job["state"] == "done":
        overall = 100
    elif job["state"] in ("running", "queued"):
        overall = sum(WEIGHTS[:st]) + WEIGHTS[min(st, 4)] * snap["sp"]
    else:
        overall = sum(WEIGHTS[:st]) + WEIGHTS[min(st, 4)] * snap["sp"]
    return {**job, **{k: snap[k] for k in ("sp", "note", "detail", "subs", "idle")},
            "cprog": snap["clips"], "overall": round(overall, 1)}

def list_jobs():
    out = []
    for p in sorted(JOBS.glob("*/job.json"), key=lambda x: -x.stat().st_mtime):
        try: out.append(public(json.loads(p.read_text("utf-8"))))
        except Exception: pass
    return out

def create(source, opts=None, project="inbox"):
    opts = dict(opts or {})
    try:
        pr = projects.get(project)
    except Exception:
        raise ValueError("Create a project first, then add videos to it.")
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    (JOBS / jid).mkdir(parents=True)
    job = {"id": jid, "source": source, "title": source[-60:], "stage": 0, "state": "queued",
           "error": None, "log": [], "clips": [], "info": None,
           "project": project, "brief": pr.get("brief", {}),
           "settings": {**settings.get()["defaults"], **pr.get("defaults", {}), **opts}}
    save(job)
    PROG[jid] = Tracker(jid)
    _pool.submit(run_job, jid)
    try: from . import library; library.sync_async()
    except Exception: pass
    return job

def mark_orphans():
    """Called at server start: a job left 'running' lost its worker when the server restarted."""
    for p in JOBS.glob("*/job.json"):
        try:
            j = json.loads(p.read_text("utf-8"))
            if j.get("state") in ("running", "queued"):
                j["state"] = "interrupted"; j["error"] = "Interrupted (the app was restarted). Press Resume."
                p.write_text(json.dumps(j, indent=1), "utf-8")
        except Exception:
            pass

def resume(jid):
    job = update(jid, lambda j: j.update(state="queued", error=None))
    PROG[jid] = Tracker(jid)
    _pool.submit(run_job, jid)
    return job

def refind(jid):
    """Pick moments again with the project's CURRENT brief. Reuses the download and transcript."""
    def f(j):
        sync_project(j)
        j["clips"] = []; _drop_auto_webcam(j); j["state"] = "queued"; j["error"] = None
    update(jid, f)
    PROG[jid] = Tracker(jid)
    _pool.submit(run_job, jid)
    return load(jid)

def _drop_auto_webcam(j):
    """Forget the detected webcam so it is found again, but never one the user drew by hand."""
    if not (j.get("webcam") or {}).get("manual"): j.pop("webcam", None)

def set_webcam(jid, box):
    """box = [x1, y1, x2, y2] as fractions of the frame, or None for 'there is no webcam'."""
    def f(j):
        if box is None: j["webcam"] = {"checked": True, "box": None, "manual": True}
        else:
            x1, y1, x2, y2 = [max(0.0, min(1.0, float(v))) for v in box]
            if x2 - x1 < 0.04 or y2 - y1 < 0.04: raise ValueError("That area is too small to be a webcam")
            j["webcam"] = {"checked": True, "box": [x1, y1, x2, y2], "manual": True}
    return update(jid, f)

def sync_project(j):
    """Make a video follow its project again (goals + defaults), unless it has its own settings."""
    if j.get("override"): return
    try:
        pr = projects.get(j.get("project", "inbox"))
        j["brief"] = pr.get("brief", {})
        keep = j["settings"].get("narration")
        j["settings"].update(pr.get("defaults", {}))
        if keep is not None: j["settings"]["narration"] = keep
    except Exception: pass

STEPS = ["download", "transcribe", "moments", "render", "export"]

def redo(jid, step, through_end=False):
    """Redo one pipeline step (0-4). Earlier steps are reused from disk. through_end also redoes later steps."""
    jd = JOBS / jid
    if load(jid)["state"] in ("running", "queued"):
        raise RuntimeError("Wait for the video to finish or cancel it first")
    def f(j):
        sync_project(j)
        if step == 2 or (through_end and step < 2):   # only a new moment search replaces the clips
            j["clips"] = []
        if step == 3 or (through_end and step < 3):
            _drop_auto_webcam(j)
        j["state"] = "queued"; j["error"] = None
    if step <= 0:
        for p in list(jd.glob("source.*")) + list(jd.glob("sound.*")) + [jd / "light.json", jd / "stream.json"]:
            try: p.unlink()
            except Exception: pass
    elif step == 1:
        for p in (jd / "transcript.json", jd / "audio.wav"):
            try: p.unlink()
            except Exception: pass
        shutil.rmtree(jd / "transcript_parts", ignore_errors=True)
    update(jid, f)
    PROG[jid] = Tracker(jid)
    _pool.submit(run_job, jid, step, 4 if through_end else step)
    return load(jid)

def set_override(jid, enabled, brief=None, settings_in=None):
    def f(j):
        j["override"] = bool(enabled)
        if enabled:
            if brief is not None: j["brief"] = projects._brief(brief)
            if settings_in:
                j["settings"].update(projects._defaults(settings_in))
        else:       # back to project: drop this video's own values first so none of them linger
            for k in ("mode", "count", "minlen", "maxlen", "layout", "captions", "language", "whisper_model", "censor"):
                j["settings"].pop(k, None)
            j["settings"].update(settings.get()["defaults"])
            sync_project(j)
    return update(jid, f)

def remove(jid):
    import shutil
    T = PROG.get(jid)
    if load(jid)["state"] in ("running", "queued"):
        raise RuntimeError("Cancel the job first")
    shutil.rmtree(JOBS / jid, ignore_errors=True); PROG.pop(jid, None)
    try: from . import library; library.sync_async()
    except Exception: pass

def cancel(jid):
    T = PROG.get(jid)
    if T: T.cancel = True
    return bool(T)

def _logger(jid):
    def f(msg):
        def a(j): j["log"] = (j["log"] + [msg])[-40:]
        update(jid, a)
    return f

def run_job(jid, start=0, stop=4):
    from .workload import media_worker

    def check_cancelled():
        tracker = PROG.get(jid)
        if tracker and tracker.cancel:
            raise Cancelled()

    try:
        with media_worker(cancelled=check_cancelled):
            _run_job(jid, start, stop)
    except Cancelled:
        update(jid, lambda job: job.update(state="cancelled", error="Cancelled"))
    except (OSError, TimeoutError) as exc:
        update(jid, lambda job: job.update(state="error", error=str(exc)))


def _run_job(jid, start=0, stop=4):
    T = PROG.setdefault(jid, Tracker(jid))
    log = _logger(jid)
    _tm = {"i": None, "t": time.time()}
    def _lap(final=False):
        """Add the time spent in the stage that just ended to the job's record (kept across resumes)."""
        now = time.time()
        if _tm["i"] is not None and _tm["i"] < len(STAGES):
            name = STAGES[_tm["i"]]
            def f(j): d = j.setdefault("timings", {}); d[name] = round(d.get(name, 0) + now - _tm["t"], 1)
            update(jid, f)
        _tm["t"] = now
    def stage(i, names):
        _lap(); _tm["i"] = i
        update(jid, lambda j: j.update(stage=i, state="running")); T.plan(names)
    try:
        job = load(jid); st = job["settings"]; jd = JOBS / jid
        feat = settings.get()["features"]
        is_url = job["source"].startswith(("http://", "https://"))
        around = settings.get()["video"].get("chat_scope") == "around"
        if is_url and start <= 2 and feat["chat_replay"] and not around and not (st.get("range") and extras.chat_site(job["source"]) in ("twitch", "kick")):   # chat downloads alongside the sound and transcript
            try: extras.prefetch_chat(job["source"], jd, (job.get("info") or {}).get("duration"))
            except Exception: pass
        def _finish():
            _lap(); _tm["i"] = None
            tm = (load(jid).get("timings") or {})
            if tm: log("Time spent: " + " · ".join(f"{k} {int(v // 60)}m {int(v % 60):02d}s" for k, v in tm.items()))
            T.finish_all(); update(jid, lambda j: j.update(state="done"))

        if start <= 0:
            stage(0, ["Read video info", "Download video", "Download audio", "Merge"] if is_url else ["Read file", "Copy file"])
            video, title, info = analyze.ingest(job["source"], jd, log, T)
            light = bool(info.pop("light", False)); info.pop("full_size", None)
            meta = None
            try: meta = json.loads((jd / "meta.json").read_text("utf-8")) if (jd / "meta.json").exists() else None
            except Exception: meta = None
            vid_val = video.name if video.parent.resolve() == jd.resolve() else str(video)
            update(jid, lambda j: j.update(title=title or j["title"], info=info, **({"meta": meta} if meta else {}),
                                           **({"light": True, "sound": video.name, "video": None} if light else {"video": vid_val})))
            try: from . import library; library.sync_async()      # the folder is named after the real title
            except Exception: pass
        else:
            video = _ensure_source(jid, T, log); info = load(jid)["info"]
        if stop <= 0: return _finish()

        if start <= 1:
            stage(1, ["Extract audio", "Load speech model", "Transcribe speech"])
            lg = st.get("language"); lg = lg if lg not in (None, "", "auto") else None
            tr = analyze.transcribe(video, jd, log, T, info["duration"], lg, st.get("whisper_model") or None)
            log(f"Transcript: {len(tr['words'])} words, language {tr['language']}")
            if tr['language'] in analyze.NON_LATIN and tr.get('model') in ('tiny', 'base', 'small', 'distil-large-v3') and not st.get('whisper_model'):
                log(f"Detected {tr['language']}: redoing the transcript with the large-v3 speech model for accuracy")
                stage(1, ["Extract audio", "Load speech model", "Transcribe speech"])
                tr = analyze.transcribe(video, jd, log, T, info["duration"], lg, "large-v3")
        else:
            tr = analyze.load_transcript(jd / "transcript.json")
        if stop <= 1: return _finish()

        if start <= 2:
            yt = "youtube.com" in job["source"] or "youtu.be" in job["source"]
            use_chat = feat["chat_replay"] and extras.chat_site(job["source"]) is not None
            use_cmt = feat.get("comment_times", True) and yt
            light = bool(load(jid).get("light"))
            use_ocr = st["mode"] == "gaming" and feat["ocr"] and not light
            if light and st["mode"] == "gaming" and feat["ocr"]: log("Save space: on-screen text is skipped (only the sound was downloaded)")
            use_ai = feat["llm_rating"] and bool(llm.model_id("rating"))
            names = (["Loudness map"] + (["Chat replay"] if use_chat else []) + (["Viewer comments"] if use_cmt else []) + (["Read on-screen text"] if use_ocr else [])
                     + (["Sound events"] if feat.get("sounds", True) else []) + (["Picture motion"] if feat.get("motion") else [])
                     + ["Score moments"] + (["AI rating"] if use_ai else []) + ["Pick best"])
            stage(2, names)
            extra = []
            T.set("Loudness map", None, "Measuring volume second by second")
            energy = analyze.audio_energy(video)
            T.done("Loudness map", f"{len(energy)} seconds measured")
            if use_chat and around and info["duration"] > analyze.LONG_AUDIO and extras.chat_site(job["source"]) == "youtube":
                secs = extras.loud_sections(energy, info["duration"])          # read chat only around the loudest moments
                (jd / "chat_sections.json").write_text(json.dumps(secs), "utf-8")
                log(f"Chat replay: reading only around {len(secs)} loud stretches ({int(sum(b - a for a, b in secs) // 60)} minutes of {int(info['duration'] // 60)})")
                extras.prefetch_chat(job["source"], jd, info["duration"], secs)
            if use_chat:
                T.set("Chat replay", None, "Fetching chat")
                c = extras.chat_signal(job["source"], jd, info["duration"], log, st.get("range"),
                                       prog=lambda f, d: T.set("Chat replay", f, d))
                if c is not None: extra.append(c)
                T.done("Chat replay")
            if use_cmt:
                T.set("Viewer comments", None, "Looking for times viewers wrote in comments")
                try:
                    cs = extras.comment_signal(job["source"], info["duration"], log)
                    if cs is not None: extra.append(cs)
                except Exception as e: log(f"Viewer comments skipped ({type(e).__name__})")
                T.done("Viewer comments")
            sig = {}
            if feat.get("sounds", True):
                T.set("Sound events", None, "Listening for laughter, cheering and shouting")
                try:
                    from . import senses
                    ev = senses.sounds(jd / "audio.wav", info["duration"]); sig["sound"] = np.max([ev[k] for k in ev], axis=0)
                    for k in ("laugh", "shout", "crowd"):
                        if k in ev: sig[f"sound_{k}"] = ev[k]
                    T.done("Sound events", f"{int((sig['sound'] > 0.3).sum())} seconds with a notable sound")
                except Exception as e: log(f"Sound events skipped ({type(e).__name__})"); T.done("Sound events", "skipped")
            if not light:
                try:
                    from . import senses
                    vsf = jd / "visual_states.npz"
                    stat = video.stat()
                    cache_key = json.dumps([str(video.resolve()), stat.st_size, stat.st_mtime_ns,
                                            senses.VISUAL_CACHE_VERSION, info["duration"], 1])
                    visual = None
                    if vsf.exists():
                        try:
                            with np.load(vsf) as cached:
                                if cached["key"].item() == cache_key:
                                    visual = {key: cached[key] for key in ("cutscene", "menu", "flash")}
                        except (OSError, ValueError, KeyError):
                            pass
                    if visual is None:
                        visual = senses.visual_states(video, info["duration"])
                        np.savez(vsf, key=cache_key, **visual)
                    sig.update(visual)
                except Exception as e:
                    log(f"Visual states skipped ({type(e).__name__})")
            if use_ocr:
                oe = extras.ocr_events(video, info["duration"], log, energy=energy,
                                       prog=lambda f, d="": T.set("Read on-screen text", f, d), sig=sig)
                if oe:
                    if oe.get("combined") is not None:
                        extra.append(oe["combined"])
                    for k in ("kill", "damage", "story", "menu", "tags"):
                        if k in oe: sig[f"ocr_{k}"] = oe[k]
                T.done("Read on-screen text")
            if feat.get("motion") and not light:
                T.set("Picture motion", None, "Measuring how much the picture changes")
                try:
                    from . import senses
                    mf = jd / "motion-v1.npz"
                    stat = video.stat()
                    motion_key = json.dumps([str(video.resolve()), stat.st_size, stat.st_mtime_ns, info["duration"]])
                    motion = None
                    if mf.exists():
                        try:
                            with np.load(mf) as cached:
                                if cached["key"].item() == motion_key:
                                    motion = cached["motion"]
                        except (OSError, ValueError, KeyError):
                            pass
                    if motion is None:
                        motion = senses.motion(video, info["duration"])[0]
                        np.savez(mf, key=motion_key, motion=motion)
                    sig["motion"] = motion
                    T.done("Picture motion")
                except Exception as e: log(f"Picture motion skipped ({type(e).__name__})"); T.done("Picture motion", "skipped")
            if st.get("whole") or extras.twitch_kind(job["source"]) == "clip":   # a reshared short or a Twitch clip: one clip, the whole video
                words = " ".join(s["text"].strip() for s in tr.get("segments", []))
                clips = [{"id": 1, "start": 0.0, "end": round(float(info["duration"]), 2), "score": 100, "title": (load(jid).get("title") or "Clip")[:90],
                          "tags": [], "text": words[:600], "idea": "Reshare" if st.get("whole") else "Twitch clip", "feat": [],
                          "why": "Reshared short, with credit" if st.get("whole") else "A Twitch clip is used whole",
                          "lang": tr.get("language") or "en", "mode": st["mode"], "approved": True, "status": "pending",
                          "credit": (st.get("credit") or {}).get("screen")}]
            else: clips = analyze.find_moments(video, tr, info["duration"], st["mode"], int(st["count"]),
                                         float(st["minlen"]), float(st["maxlen"]), log, extra, T, energy, job.get("brief"), job.get("project"), tr.get("language"),
                                         opts={"range": st.get("range")} if st.get("range") else None, sig=sig)
            rg = st.get("range")
            if rg: clips = [c for c in clips if c["start"] >= rg[0] - 3 and c["end"] <= rg[1] + 8]   # a sentence may finish just after the end
            if (st.get("credit") or {}).get("screen"):     # reshared video: every clip names the original creator
                for c in clips: c["credit"] = st["credit"]["screen"]
            update(jid, lambda j: j.update(clips=clips))
        if stop <= 2: return _finish()

        if start <= 3:
            stage(3, ["Find webcam"] + [f"Clip {c['id']}" for c in load(jid)["clips"]])
            from .workload import check_render_space
            check_render_space(jd)
            render_all(jid, tr, log)
        if stop <= 3: return _finish()

        if start <= 4:
            stage(4, ["Write timeline"]); T.set("Write timeline", 0.3)
            try: extras.write_otio(load(jid), jd)
            except Exception as e: log(f"timeline export: {e}")
        _lap(); _tm["i"] = None
        tm = (load(jid).get("timings") or {})
        if tm: log("Time spent: " + " · ".join(f"{k} {int(v // 60)}m {int(v % 60):02d}s" for k, v in tm.items()))
        T.finish_all()
        update(jid, lambda j: j.update(state="done"))
        threading.Thread(target=learn.maybe_contribute, daemon=True).start()
    except Cancelled:
        update(jid, lambda j: j.update(state="cancelled", error="Cancelled"))
    except Exception as e:
        update(jid, lambda j: j.update(state="error", error=f"{type(e).__name__}: {e}"))
        log(traceback.format_exc()[-600:])

def _ensure_source(jid, T, log):
    """The source video (or, for Save space jobs, the sound), fetched again first if it was deleted to free disk space."""
    job = load(jid); jd = JOBS / jid
    video = jd / job["video"] if job.get("video") else None
    source = analyze.checked_source(jd, video)
    if source is not None and source.exists():
        return source
    if job.get("light") and job.get("sound") and (jd / job["sound"]).exists(): return jd / job["sound"]
    log("The source video was deleted to save space: getting it again")
    video, title, info = analyze.ingest(job["source"], jd, log, T)
    light = bool(info.pop("light", False)); info.pop("full_size", None)
    vid_val = video.name if video.parent.resolve() == jd.resolve() else str(video)
    update(jid, lambda j: j.update(info=info, **({"light": True, "sound": video.name, "video": None} if light else {"video": vid_val})))
    return video

def render_all(jid, tr, log, only=None):
    T = PROG.setdefault(jid, Tracker(jid))
    video = _ensure_source(jid, T, log)
    job = load(jid); st = job["settings"]; jd = JOBS / jid
    has_vid = bool(job.get("video")) and (Path(job["video"]).exists() if Path(job["video"]).is_absolute() else (jd / job["video"]).exists())
    light = bool(job.get("light")) and not has_vid
    if light: from . import remote
    if "webcam" not in job:   # find the webcam once per video, reuse for every clip
        if settings.get()["features"]["webcam_detect"]:
            try:
                box = render.detect_webcam(remote.stream(jid)["v"] if light else video, job["info"]["duration"], job["info"]["width"],
                                           job["info"]["height"], n=10 if light else 30,
                                           prog=lambda f: T.set("Find webcam", f, f"{int(f * 100)}% of {10 if light else 30} sample frames"))
            except Cancelled: raise
            except Exception as e:
                box = None; log(f"webcam detect: {e}")
        else:
            box = None
        update(jid, lambda x: x.update(webcam={"checked": True, "box": list(box) if box else None}))
        log("Webcam found" if box else "No webcam overlay found")
        job = load(jid)
    T.done("Find webcam", "found" if job["webcam"]["box"] else "none found")
    ids = [c["id"] for c in job["clips"] if c["approved"] and (only is None or c["id"] in only)]
    def setc(cid, **kw):
        def f(j): next(x for x in j["clips"] if x["id"] == cid).update(kw)
        update(jid, f)
    for n, cid in enumerate(ids):
        T.check()
        clip = dict(next(c for c in load(jid)["clips"] if c["id"] == cid))
        setc(cid, status="rendering")
        name = f"Clip {cid}"
        T.clips[cid] = {"f": 0.0, "note": "Starting"}
        def cprog(f, note=None, cid=cid, name=name):
            c = T.clips.setdefault(cid, {"f": 0.0, "note": ""})
            c["f"] = f
            if note: c["note"] = note
            T.set(name, f, f"{int(f * 100)}% · {c['note']}")
        out = jd / "clips" / f"clip{cid}.mp4"; out.parent.mkdir(exist_ok=True)
        try:
            oi = {}; src, tr_c, clip_c, off = video, tr, clip, 0.0
            if light:                         # fetch just this part of the picture, then render it like a normal source
                cprog(0.01, "Fetching this part of the video")
                src, off = remote.piece(jid, float(clip["start"]), float(clip["end"]), log=lambda m: log(f"clip {cid}: {m}"))
                tr_c, clip_c = remote.shifted(tr, clip, off)
            from .workload import check_render_space
            check_render_space(out, clip_c["end"] - clip_c["start"], copies=2)
            used = render.render_clip(src, job["info"], tr_c, clip_c, out, st["layout"],
                                      clip.get("caption_style") or st["captions"],
                                      st["captions"] != "off", log, cprog, st["mode"], job.get("webcam"),
                                      st.get("narration"), st.get("censor"), out_info=oi)
            if off and oi.get("hook_src"): oi["hook_src"] = [round(oi["hook_src"][0] + off, 2), round(oi["hook_src"][1] + off, 2)]
            extra = {k: oi[k] for k in ("hook", "hook_src") if k in oi}
            setc(cid, status="done", file=f"clips/{out.name}", layout_used=used,
                 rev=clip.get("rev", 0) + 1, fx={k: v for k, v in oi.items() if k not in ("hook", "hook_src")}, **extra)
            T.done(name, f"layout: {used}")
        except Cancelled:
            setc(cid, status="pending"); raise
        except Exception as e:
            setc(cid, status="error"); log(f"clip {cid}: {e}"); T.done(name, "failed")
        T.clips.pop(cid, None)

PREVIEWS = {}      # (jid, cid) -> {"state", "f", "note", "file", "error", "t"}

def preview(jid, cid, changes):
    """Render the clip with unsaved editor changes into a separate draft file, so the user can watch it before saving.
    Same pipeline as the real render (crop, captions, look), fastest encode. The saved clip and its file are untouched."""
    key = (jid, int(cid)); cur = PREVIEWS.get(key)
    if cur and cur["state"] == "running": return cur
    P = PREVIEWS[key] = {"state": "running", "f": 0.0, "note": "Starting", "file": None, "error": None, "t": time.time()}
    def go():
        try:
            job = load(jid); st = job["settings"]; jd = JOBS / jid
            clip = dict(next(c for c in job["clips"] if c["id"] == int(cid))); clip.update(changes)
            if clip["end"] - clip["start"] < 3: raise ValueError("The clip is shorter than 3 seconds.")
            tr = analyze.load_transcript(jd / "transcript.json")
            def prog(f, note=None):
                P["f"] = max(P["f"], min(0.99, float(f or 0)))
                if note: P["note"] = note
            log = lambda m: None
            src, tr_c, clip_c, off = None, tr, clip, 0.0
            if job.get("video") and (jd / job["video"]).exists():
                src = analyze.checked_source(jd, jd / job["video"])
            elif job.get("light"):
                from . import remote
                prog(0.01, "Fetching this part of the video")
                src, off = remote.piece(jid, float(clip["start"]), float(clip["end"]), log=log)
                tr_c, clip_c = remote.shifted(tr, clip, off)
            else: raise FileNotFoundError("The source video was deleted to save space. Use Save and render instead.")
            out = jd / "clips" / f"preview{cid}.mp4"; out.parent.mkdir(exist_ok=True)
            render.DRAFT.on = True
            try:
                from .workload import check_render_space, media_worker
                with media_worker():
                    check_render_space(out, clip["end"] - clip["start"], copies=2)
                    render.render_clip(src, job["info"], tr_c, clip_c, out, st["layout"], clip.get("caption_style") or st["captions"],
                                       st["captions"] != "off", log, prog, st["mode"], job.get("webcam"), st.get("narration"), st.get("censor"), out_info={})
            finally: render.DRAFT.on = False
            P.update(state="done", f=1.0, note="Ready", file=f"clips/{out.name}", t=time.time())
        except Exception as e:
            P.update(state="error", error=str(e)[:300] or type(e).__name__)
    threading.Thread(target=go, daemon=True).start()
    return P

def rerender(jid, ids):
    def go():
        T = PROG.setdefault(jid, Tracker(jid)); T.cancel = False
        try:
            update(jid, lambda j: j.update(state="running", stage=3))
            T.plan(["Find webcam"] + [f"Clip {i}" for i in ids])
            tr = analyze.load_transcript(JOBS / jid / "transcript.json")
            from .workload import media_worker
            with media_worker():
                render_all(jid, tr, _logger(jid), only=set(ids))
            try: extras.write_otio(load(jid), JOBS / jid)
            except Exception: pass
            T.finish_all()
            update(jid, lambda j: j.update(state="done", stage=4))
        except Cancelled:
            update(jid, lambda j: j.update(state="cancelled", error="Cancelled"))
        except Exception as e:
            update(jid, lambda j: j.update(state="error", error=f"{type(e).__name__}: {e}"))
    _pool.submit(go)
