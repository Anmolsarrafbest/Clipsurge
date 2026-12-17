# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Clipsurge web server: python -m clipsurge.server"""
from .video_gpu import run_video
import datetime, json, re, shutil, threading
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory, mkdtemp
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from . import learn, outline, assist, platforms, tiktok, insights, updater, transfers, library, models, jobs, llm, youtube, extras, settings, projects, fsbrowse, analyze
from .config import JOBS, WEB, DATA, ROOT

app = FastAPI(title="Clipsurge")
projects.ensure_inbox()
jobs.mark_orphans()
library.sync_async()
threading.Thread(target=extras.sched_loop, daemon=True).start()
try:
    from . import watcher; watcher.start()
except Exception: pass

def _clip(job, cid):
    c = next((c for c in job["clips"] if c["id"] == cid), None)
    if not c: raise HTTPException(404)
    return c

@app.get("/api/settings")
def get_settings():
    return {"settings": settings.public(), "presets": llm.PRESETS, "youtube": youtube.state(),
            "mcp": {
                "json": {"mcpServers": {"clipsurge": {
                    "command": str(__import__("clipsurge.osx", fromlist=["x"]).venv_python(ROOT)).replace("\\", "/"),
                    "args": ["-m", "clipsurge.mcp_server"],
                    "env": {"PYTHONPATH": str(ROOT).replace("\\", "/")}}}},
                "claude_code": f'claude mcp add clipsurge --env PYTHONPATH={str(ROOT).replace(chr(92), "/")} -- '
                               f'{str(__import__("clipsurge.osx", fromlist=["x"]).venv_python(ROOT)).replace(chr(92), "/")} -m clipsurge.mcp_server',
                "hermes": f'hermes mcp add clipsurge --command "{str(__import__("clipsurge.osx", fromlist=["x"]).venv_python(ROOT)).replace(chr(92), "/")}" '
                          f'--env PYTHONPATH={str(ROOT).replace(chr(92), "/")} --args -m clipsurge.mcp_server'}}


@app.post("/api/settings")
def set_settings(body: dict):
    settings.save(body); return get_settings()

@app.post("/api/ai/test")
def ai_test(p: dict):
    if p.get("api_key") == settings.MASK:
        old = next((x for x in settings.get()["ai"]["providers"] if x["id"] == p.get("id")), {})
        p["api_key"] = old.get("api_key", "")
    return llm.test(p)

# ---------- model hub ----------
@app.get("/api/hw")
def api_hw(): return models.hardware()

@app.get("/api/setup/plan")
def setup_plan():
    """What this PC can run, for the first-run setup: speech model, a fitting local AI model size, and what is connected now."""
    hw = models.hardware(); vram = max([g.get("total") or 0 for g in hw.get("gpus") or []] or [0]); ram = hw.get("ram_total") or 0
    try: wp = models.whisper_plan("auto")
    except Exception as e: wp = {"model": "small", "device": "cpu", "reason": str(e)[:80]}
    if vram >= 12: ai = {"size": "7B to 8B, Q4_K_M (about 4.7 GB)", "repo": "bartowski/Qwen2.5-7B-Instruct-GGUF", "note": "Your graphics card has room for it next to the speech model. A 14B model also fits if you want better answers."}
    elif vram >= 6: ai = {"size": "7B to 8B, Q4_K_M (about 4.7 GB)", "repo": "bartowski/Qwen2.5-7B-Instruct-GGUF", "note": "Fits an 8 GB card. Clipsurge unloads the speech model before rating moments."}
    elif ram >= 12: ai = {"size": "3B to 4B, Q4_K_M (about 2 GB)", "repo": "bartowski/Qwen2.5-3B-Instruct-GGUF", "note": "Runs on the processor. Slower, but it works."}
    else: ai = {"size": "none recommended", "repo": "", "note": "This PC has little memory. Clipsurge works without an AI model; it uses loudness, speech and your goals."}
    model = llm.model_id("rating")
    return {"hw": hw, "vram": vram, "whisper": wp, "ai": ai, "ai_connected": model or "", "setup_done": bool(settings.get().get("setup_done")),
            "projects": len(projects.all_projects()),
            "captions_ok": __import__("clipsurge.config", fromlist=["x"]).ffmpeg_can_caption(), "captions_fix": "" if __import__("clipsurge.config", fromlist=["x"]).ffmpeg_can_caption() else __import__("clipsurge.config", fromlist=["x"]).NO_CAPTIONS}

@app.get("/api/models/speech")
def api_speech(): return models.speech_catalog()

class DlIn(BaseModel):
    kind: str
    name: str = ""
    repo: str = ""
    file: str = ""

@app.post("/api/models/download")
def api_download(d: DlIn):
    if d.kind == "speech": models.download_speech(d.name)
    elif d.kind == "gguf": models.download_gguf(d.repo, d.file)
    elif d.kind == "runtime": models.install_runtime()
    else: raise HTTPException(400, "unknown kind")
    return {"ok": True}

@app.post("/api/models/speech/delete")
def api_speech_del(d: DlIn):
    models.delete_speech(d.name); return {"ok": True}

@app.get("/api/models/downloads")
def api_dls(): return models.downloads()

@app.get("/api/models/hf/search")
def api_hf_search(q: str = ""):
    try: return models.hf_search(q)
    except Exception as e: raise HTTPException(502, f"Could not reach Hugging Face ({type(e).__name__})")

@app.get("/api/models/hf/files")
def api_hf_files(repo: str):
    try: return models.hf_files(repo)
    except Exception as e: raise HTTPException(502, f"Could not read that repository ({type(e).__name__})")

@app.get("/api/models/local")
def api_local():
    return {"models": models.local_models(), "status": models.local_status()}

@app.get("/api/models/plan")
def api_plan(path: str, ctx: int = 8192):
    try: return models.plan_llm(path, ctx)
    except Exception as e: raise HTTPException(400, str(e))

class RunIn(BaseModel):
    path: str
    ctx: int = 8192

class ImportIn(BaseModel):
    kind: str          # gguf | folder | speech
    path: str

@app.post("/api/models/import")
def api_import(b: ImportIn):
    try:
        if b.kind == "gguf": r = models.import_gguf(b.path); return {"added": [Path(b.path).name] if r["new"] else [], "skipped": [] if r["new"] else [Path(b.path).name]}
        if b.kind == "folder": return models.import_folder(b.path)
        if b.kind == "speech": r = models.import_speech(b.path); return {"added": [r["id"]] if r["new"] else [], "skipped": [] if r["new"] else [r["id"]]}
    except Exception as e: raise HTTPException(400, str(e))
    raise HTTPException(400, "unknown kind")

@app.get("/api/models/import/suggest")
def api_import_suggest(): return {"folders": models.suggest_folders()}

@app.post("/api/models/local/run")
def api_run(r: RunIn):
    try: return models.run_local(r.path, r.ctx)
    except Exception as e: raise HTTPException(400, str(e))

@app.post("/api/models/local/stop")
def api_stop(): models.stop_local(); return {"ok": True}

@app.post("/api/models/local/delete")
def api_del_local(r: RunIn): models.delete_gguf(r.path); return {"ok": True}

@app.get("/api/status")
def status():
    p = llm.provider("rating")
    busy = sum(1 for j in jobs.list_jobs() if j["state"] in ("running", "queued"))
    ms = models.local_status(); up = [u for u in transfers.list_uploads() if u.get("state") in ("queued", "running", "uploading")]
    return {"llm": llm.model_id("rating"), "provider": p["name"] if p else None, "busy": busy,
            "local_model": (Path(ms["file"]).stem if ms["running"] and ms["file"] else None), "uploads": len(up)}

@app.get("/api/update")
def update_check(force: bool = False):
    return {**updater.check(force), "progress": updater.status()}

@app.get("/api/update/status")
def update_status():
    return updater.status()

@app.post("/api/update/apply")
def update_apply():
    busy = sum(1 for j in jobs.list_jobs() if j["state"] in ("running", "queued"))
    try: return updater.apply(busy)
    except RuntimeError as e: raise HTTPException(400, str(e))

@app.post("/api/restart")
def restart_service():
    """Starts a fresh server after this one exits. Jobs in progress become 'interrupted' (Resume)."""
    import os, subprocess, sys
    try: models.stash_for_restart()
    except Exception: pass
    subprocess.Popen([sys.executable, "-m", "clipsurge.relaunch"], cwd=str(ROOT), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     **__import__('clipsurge.osx', fromlist=['bg']).bg(True))      # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    threading.Timer(0.7, lambda: os._exit(0)).start()
    return {"restarting": True}

_SZ = {}
def _dsize(p, ttl=20):
    """Folder size in bytes, cached briefly (walking big folders is slow)."""
    import os, time
    k = str(p); hit = _SZ.get(k)
    if hit and time.time() - hit[0] < ttl: return hit[1]
    tot = 0
    for root, _, fs in os.walk(p):
        for f in fs:
            try: tot += os.path.getsize(os.path.join(root, f))
            except OSError: pass
    _SZ[k] = (time.time(), tot); return tot

def _fsz(p):
    try: return p.stat().st_size
    except OSError: return 0

def _parts(jid):
    """What is inside one video's folder, grouped for people: original, clips (each), transcript, other."""
    d = JOBS / jid
    src, clips, text, other = [], [], [], []
    for p in sorted(d.iterdir()) if d.is_dir() else []:
        n = p.name.lower()
        if p.is_dir() and n == "clips":
            for c in sorted(p.iterdir()):
                clips.append({"name": c.name, "size": _fsz(c) if c.is_file() else _dsize(c), "rel": f"clips/{c.name}"})
        elif n.startswith("source."): src.append({"name": p.name, "size": _fsz(p), "rel": p.name})
        elif n in ("transcript.json", "audio.wav", "energy.json") or n.endswith((".srt", ".otio", ".edl")):
            text.append({"name": p.name, "size": _fsz(p), "rel": p.name})
        else: other.append({"name": p.name, "size": _fsz(p) if p.is_file() else _dsize(p), "rel": p.name})
    g = lambda label, items, rel="": {"label": label, "size": sum(i["size"] for i in items), "items": items, "rel": rel}
    out = [g("Original video", src), g(f"Clips ({len([c for c in clips if c['name'].endswith('.mp4')])})", clips, "clips"),
           g("Transcript and audio", text), g("Other", other)]
    return [x for x in out if x["items"]]

@app.get("/api/storage")
def storage(pid: str | None = None):
    """Space Clipsurge uses. With pid: that project's videos, their folders and the total."""
    if pid is None:
        return {"total": _dsize(DATA), "path": str(DATA)}
    try: projects.get(pid)
    except FileNotFoundError: raise HTTPException(404)
    vids = [{"id": j["id"], "title": j.get("title"), "size": _dsize(JOBS / j["id"]), "path": str(JOBS / j["id"]),
             "parts": _parts(j["id"])} for j in jobs.list_jobs() if j.get("project") == pid]
    pr = projects.get(pid)
    pd = library.project_dir(pid)
    return {"name": pr["name"], "total": sum(v["size"] for v in vids), "path": str(pd or JOBS), "videos": vids}

class OpenIn(BaseModel):
    job: str | None = None
    project: str | None = None  # open that project's Explorer folder
    sub: str | None = None      # file or folder inside that video's folder

@app.post("/api/open-folder")
def open_folder(body: OpenIn):
    """Show a video's folder (or the videos folder) in Windows Explorer."""
    import os, subprocess
    if body.project and not body.job:
        library.sync()
        pd = library.project_dir(body.project)
        if pd is None: raise HTTPException(404, "Project not found")
        from . import osx; osx.reveal(pd); return {"opened": str(pd)}
    p = ((JOBS / body.job / (body.sub or "")) if body.job else JOBS).resolve()
    if p != JOBS.resolve() and JOBS.resolve() not in p.parents: raise HTTPException(400, "Not a Clipsurge folder")
    if not p.exists(): raise HTTPException(404, "That does not exist any more")
    from . import osx; osx.reveal(p, select=True)        # opens the folder with the file highlighted
    return {"opened": str(p)}

@app.get("/api/memory")
def memory():
    """GPU and system memory in use, plus the models Clipsurge itself loaded (those it can unload)."""
    hw = models.hardware()
    g = hw["gpus"][0] if hw["gpus"] else None
    ls = models.local_status()
    busy = [j for j in jobs.list_jobs() if j["state"] in ("running", "queued")]
    return {"vram_used": g["used"] if g else None, "vram_total": g["total"] if g else None,
            "ram_used": hw["ram_total"] - hw["ram_free"], "ram_total": hw["ram_total"],
            "llm": {"loaded": ls["running"], "ready": ls["ready"], "name": ls["file"]},
            "busy": len(busy), "storage": _dsize(DATA, 60)}

@app.get("/api/models/loaded")
def api_loaded():
    from . import loaded
    return loaded.listing()

class OffIn(BaseModel):
    id: str

@app.post("/api/models/offload")
def api_offload(b: OffIn):
    from . import loaded
    try: return loaded.offload(b.id)
    except Exception as e: raise HTTPException(400, str(e))

@app.post("/api/models/unload")
def unload_models():
    """Unload what Clipsurge loaded (its managed local language model). Other apps' models are left alone."""
    was = models.local_status()["running"]
    models.stop_local()
    return {"unloaded": ["language model"] if was else []}

@app.post("/api/stop")
def stop_service():
    """Shut Clipsurge down (no relaunch). Videos in progress become 'interrupted' and can be resumed later."""
    import os
    try: models.stop_local()
    except Exception: pass
    threading.Timer(0.7, lambda: os._exit(0)).start()
    return {"stopping": True}

@app.get("/api/jobs/{jid}/local_media")
def job_local_media(jid: str):
    """What plays without the internet (Save space jobs): the sound file and fetched pieces. Plus whether the site answers."""
    from . import remote
    try: j = jobs.load(jid)
    except Exception: raise HTTPException(404, "No such video")
    out = remote.local_media(jid); out["reachable"] = remote.reachable(j.get("source")) if j.get("light") else True
    return out

@app.get("/api/themes")
def themes_list():
    from . import themes
    return {"themes": themes.all_themes()}

@app.get("/api/themes/fonts")
def themes_fonts():
    from . import themes
    return {"fonts": themes.fonts()}

@app.post("/api/themes")
def themes_new(d: dict):
    from . import themes
    try: return themes.save(d)
    except ValueError as e: raise HTTPException(400, str(e))

@app.put("/api/themes/{tid}")
def themes_edit(tid: str, d: dict):
    from . import themes
    try: return themes.save(d, tid)
    except KeyError: raise HTTPException(404, "Built-in themes cannot be changed. Save a copy instead.")
    except ValueError as e: raise HTTPException(400, str(e))

@app.delete("/api/themes/{tid}")
def themes_del(tid: str):
    from . import themes
    try: themes.delete(tid); return {"ok": True}
    except KeyError: raise HTTPException(404, "No such theme")

@app.get("/api/activity")
def activity():
    """Everything being worked on right now, plus what is scheduled: for the activity button next to SurgeAI."""
    stages = {0: "Getting the video", 1: "Getting the video", 2: "Finding moments", 3: "Making clips", 4: "Finishing"}
    names = {p["id"]: p.get("name") or p["id"] for p in projects.all_projects()}
    js = [{"id": j["id"], "title": j.get("title"), "state": j["state"], "overall": j.get("overall"), "project": j.get("project"),
           "project_name": names.get(j.get("project"), j.get("project")), "step": j.get("note") or stages.get(j.get("stage", 0), ""),
           "detail": j.get("detail") or ""} for j in jobs.list_jobs() if j.get("state") in ("running", "queued")]
    ups = [{k: u.get(k) for k in ("id", "title", "state", "progress", "platform", "jid")} for u in transfers.list_uploads() if u.get("state") in ("queued", "uploading")]
    pv = [{"jid": k[0], "cid": k[1], "f": v.get("f")} for k, v in list(jobs.PREVIEWS.items()) if v.get("state") == "running"]
    sch = sorted((i for i in extras.sched_list() if i.get("state") in ("waiting", "uploading")), key=lambda i: i.get("when", 0))
    sched = []
    for i in sch[:8]:
        try: c = next(c for c in jobs.load(i["job"])["clips"] if c["id"] == i["clip"]); title = c.get("title")
        except Exception: title = None
        sched.append({"id": i.get("id"), "when": i.get("when"), "state": i.get("state"), "title": title or f"Clip {i.get('clip')}"})
    return {"jobs": js, "uploads": ups, "previews": pv, "scheduled": sched, "scheduled_total": len(sch),
            "active": bool(js or ups or pv)}

@app.get("/api/jobs")
def list_jobs():
    return [{k: j.get(k) for k in ("id", "title", "state", "overall", "project")} for j in jobs.list_jobs()]

# ---------- projects ----------
def _proj_view(pr, with_jobs=False):
    js = [j for j in jobs.list_jobs() if j.get("project") == pr["id"]]
    clips = sum(len(j["clips"]) for j in js)
    out = {**pr, "videos": len(js), "clips": clips,
           "running": sum(1 for j in js if j["state"] in ("running", "queued")),
           "last": max([0] + [float(__import__("time").mktime(__import__("time").strptime(j["id"][:15], "%Y%m%d-%H%M%S"))) for j in js]),
           "thumbs": [j["id"] for j in js if j.get("video")][:8]}
    if with_jobs:
        out["jobs"] = js
    return out

@app.get("/api/projects")
def list_projects():
    return [_proj_view(p) for p in projects.all_projects()]

class ProjectIn(BaseModel):
    name: str = ""
    description: str = ""
    brief: dict | None = None
    defaults: dict | None = None

@app.post("/api/projects")
def new_project(p: ProjectIn):
    return _proj_view(projects.create(p.name, p.description, p.brief, p.defaults))

@app.get("/api/projects/{pid}")
def get_project(pid: str):
    try: return _proj_view(projects.get(pid), True)
    except FileNotFoundError: raise HTTPException(404)

@app.post("/api/projects/{pid}")
def edit_project(pid: str, p: dict):
    try: out = _proj_view(projects.update(pid, p), True)
    except FileNotFoundError: raise HTTPException(404)
    library.sync_async(); return out

@app.delete("/api/projects/{pid}")
def del_project(pid: str):
    for j in jobs.list_jobs():
        if j.get("project") == pid:
            if j["state"] in ("running", "queued"): raise HTTPException(400, "Cancel running videos first")
            jobs.remove(j["id"])
    projects.delete(pid); library.sync_async(); return {"ok": True}

class AddVideos(BaseModel):
    sources: list[str]
    range: str | None = None        # for every video: "1:00:00-1:30:00"

def _split_range(src):
    """A line like 'https://... 1:00:00-1:30:00' -> (link, [start, end])."""
    from .analyze import parse_range
    m = re.fullmatch(r"(.+?)\s+([\d:.]+\s*(?:-|\u2013|to)\s*[\d:.]+)\s*", src, re.I)
    if m and parse_range(m.group(2)): return m.group(1).strip(), parse_range(m.group(2))
    return src, None

@app.post("/api/projects/{pid}/videos")
def add_videos(pid: str, a: AddVideos):
    from .analyze import parse_range
    projects.get(pid)
    if a.range and a.range.strip() and not parse_range(a.range): raise HTTPException(400, "Write the part like 1:00:00-1:30:00 (at least 10 seconds)")
    made = []
    for line in [x.strip() for x in a.sources if x.strip()]:
        src, rg = _split_range(line); rg = rg or (parse_range(a.range) if a.range else None)
        made.append({"id": jobs.create(src, {"range": rg} if rg else {}, pid)["id"], "source": src, "range": rg})
    return made

class RangeReq(BaseModel):
    range: str = ""                 # "" = the whole video

@app.post("/api/jobs/{jid}/range")
def set_range(jid: str, r: RangeReq):
    """Only look for moments inside part of the video. Takes effect on the next Find moments."""
    from .analyze import parse_range
    rg = parse_range(r.range) if r.range.strip() else None
    if r.range.strip() and not rg: raise HTTPException(400, "Write the part like 1:00:00-1:30:00 (at least 10 seconds)")
    dur = (jobs.load(jid).get("info") or {}).get("duration")
    if rg and dur and rg[0] >= dur: raise HTTPException(400, "That start is after the end of the video")
    def f(j):
        if rg: j["settings"]["range"] = rg
        else: j["settings"].pop("range", None)
    jobs.update(jid, f)
    return {"range": rg}

def _upload_root():
    root = DATA / "uploads"
    root.mkdir(exist_ok=True, parents=True)
    return root


def _store_upload(file: UploadFile) -> Path:
    # The source stays linked to this path for previews, resumes and re-renders.
    name = PureWindowsPath(file.filename or "").name
    if not name or name == ".." or ":" in name or name.endswith((" ", ".")) or PureWindowsPath(name).is_reserved():
        raise HTTPException(400, "Invalid video filename")
    directory = Path(mkdtemp(prefix="video-", dir=_upload_root()))
    destination = directory / name
    partial = directory / (".uploading" if name.casefold() != ".uploading" else ".part")
    try:
        with partial.open("xb") as stream:
            shutil.copyfileobj(file.file, stream)
        partial.replace(destination)
    except BaseException:
        partial.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return destination


@app.post("/api/projects/{pid}/upload")
def upload_videos(pid: str, files: list[UploadFile] = File(...)):
    projects.get(pid)
    made = []
    for file in files:
        dst = _store_upload(file)
        made.append({"id": jobs.create(str(dst), {}, pid)["id"], "source": str(dst)})
    return made

@app.delete("/api/jobs/{jid}")
def delete_job(jid: str):
    try: jobs.remove(jid)
    except RuntimeError as e: raise HTTPException(400, str(e))
    return {"ok": True}

@app.post("/api/jobs/{jid}/refind")
def refind_job(jid: str):
    return jobs.public(jobs.refind(jid))

@app.get("/api/jobs/{jid}/energy")
def job_energy(jid: str):
    """Loudness per second (0-1), for the editor timeline. Cached."""
    f = JOBS / jid / "energy.json"
    if not f.exists():
        j = jobs.load(jid)
        e = analyze.audio_energy(JOBS / jid / (j.get("video") or j.get("sound")))
        mx = float(e.max()) or 1.0
        f.write_text(json.dumps([round(float(x) / mx, 3) for x in e]), "utf-8")
    return json.loads(f.read_text("utf-8"))

@app.get("/api/jobs/{jid}/words")
def job_words(jid: str, start: float, end: float):
    tr = analyze.load_transcript(JOBS / jid / "transcript.json")
    return [{"i": i, "w": w["w"], "s": round(w["s"], 2), "e": round(w["e"], 2)}
            for i, w in enumerate(tr["words"]) if w["w"] and w["e"] >= start - 0.3 and w["s"] <= end + 0.3]

@app.get("/api/jobs/{jid}/frame")
def job_frame(jid: str, t: float, w: int = 960):
    """One frame of the source video at time t (for the crop editor)."""
    import subprocess
    from .render import _ENV
    from .config import FFMPEG
    from . import remote
    try: img = remote.frame(jid, t, w)      # the local file, or the site's stream for Save space videos
    except remote.Unreachable as e: raise HTTPException(503, str(e))
    except Exception: img = b""
    if not img: raise HTTPException(404)
    from fastapi.responses import Response
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})

@app.get("/api/jobs/{jid}/clips/{cid}/poster")
def clip_poster(jid: str, cid: int):
    import subprocess
    from .render import _ENV
    from .config import FFMPEG
    c = _clip(jobs.load(jid), cid)
    if not c.get("file"): raise HTTPException(404)
    mp4 = JOBS / jid / c["file"]; jpg = mp4.with_suffix(".jpg")
    if not jpg.exists() or jpg.stat().st_mtime < mp4.stat().st_mtime:
        run_video([FFMPEG, "-y", "-v", "error", "-ss", str(1 + __import__("clipsurge.brand", fromlist=["x"]).intro_len()), "-i", str(mp4), "-frames:v", "1",
                        "-vf", "scale=270:-2", "-q:v", "5", str(jpg)], capture_output=True, env=_ENV)
    if not jpg.exists(): raise HTTPException(404)
    return FileResponse(jpg, headers={"Cache-Control": "max-age=3600"})

@app.get("/api/jobs/{jid}/thumb")
def job_thumb(jid: str):
    j = jobs.load(jid)
    at = min(30, max(1, (j.get("info") or {}).get("duration", 60) * 0.1))
    if j.get("light") and not j.get("video"):       # Save space: one frame from the stream, kept on disk
        t = JOBS / jid / "thumb.jpg"
        if not t.exists():
            from . import remote
            try: img = remote.frame(jid, at, 480)
            except Exception: img = b""
            if not img: raise HTTPException(404)
            t.write_bytes(img)
        return FileResponse(t, headers={"Cache-Control": "max-age=86400"})
    if not j.get("video"): raise HTTPException(404)
    t = fsbrowse.thumb(str(JOBS / jid / j["video"]), at=at)
    if not t: raise HTTPException(404)
    return FileResponse(t, headers={"Cache-Control": "max-age=86400"})

# ---------- this PC's files ----------
@app.get("/api/fs/roots")
def fs_roots(): return fsbrowse.roots()

@app.get("/api/fs")
def fs_list(path: str, kind: str = "video"):
    try: return fsbrowse.listdir(path, kind)
    except (FileNotFoundError, NotADirectoryError): raise HTTPException(404, "Folder not found")

@app.get("/api/fs/thumb")
def fs_thumb(path: str):
    t = fsbrowse.thumb(path)
    if not t: raise HTTPException(404)
    return FileResponse(t, headers={"Cache-Control": "max-age=86400"})

@app.post("/api/jobs/{jid}/resume")
def resume_job(jid: str):
    return jobs.public(jobs.resume(jid))

@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    return {"cancelled": jobs.cancel(jid)}

@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    try: return jobs.public(jobs.load(jid))
    except FileNotFoundError: raise HTTPException(404)

@app.post("/api/jobs")
def new_job(url: str = Form(""), mode: str = Form("auto"), count: int = Form(5),
                  minlen: int = Form(20), maxlen: int = Form(55),
                  layout: str = Form("auto"), captions: str = Form("pop"), project: str = Form("inbox"),
                  file: UploadFile | None = File(None)):
    src = url.strip()
    if file is not None and file.filename:
        try:
            projects.get(project)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(400, "Create a project first, then add videos to it.") from exc
        src = str(_store_upload(file))
    if not src: raise HTTPException(400, "give a link or a file")
    try:
        return jobs.create(src, {"mode": mode, "count": count, "minlen": minlen,
                                 "maxlen": maxlen, "layout": layout, "captions": captions}, project)
    except ValueError as e: raise HTTPException(400, str(e))

class ClipEdit(BaseModel):
    edit: dict | None = None
    layout_note: str | None = None
    start: float | None = None
    end: float | None = None
    title: str | None = None
    approved: bool | None = None
    caption_style: str | None = None

@app.post("/api/jobs/{jid}/clips/{cid}")
def edit_clip(jid: str, cid: int, e: ClipEdit, render: bool = False):
    data = e.model_dump(exclude_none=True)
    acts = []
    def f(j):
        c = _clip(j, cid)
        if "approved" in data and data["approved"] != c.get("approved", True): acts.append("keep_on" if data["approved"] else "keep_off")
        if any(k in data and data[k] != c.get(k) for k in ("start", "end", "edit", "caption_style")): acts.append("edit")
        c.update(data)
        if c["end"] - c["start"] < 3: raise HTTPException(400, "clip too short")
        if render and c["approved"] and c["status"] not in ("queued", "rendering"):
            c["status"] = "queued"
    job = jobs.update(jid, f)
    for a in set(acts): learn.log_event(job.get("project"), jid, _clip(job, cid), a)
    if render and _clip(job, cid)["status"] == "queued": jobs.rerender(jid, [cid])
    return _clip(job, cid)

@app.post("/api/jobs/{jid}/clips/{cid}/preview")
def clip_preview_start(jid: str, cid: int, e: ClipEdit):
    """Draft render of unsaved editor changes, to watch before saving."""
    data = {k: v for k, v in e.model_dump(exclude_none=True).items() if k in ("start", "end", "edit", "caption_style")}
    if data.get("end", 99) - data.get("start", 0) < 3: raise HTTPException(400, "clip too short")
    try: jobs.load(jid)
    except Exception: raise HTTPException(404, "No such video")
    return jobs.preview(jid, cid, data)

@app.get("/api/jobs/{jid}/clips/{cid}/preview")
def clip_preview_state(jid: str, cid: int):
    return jobs.PREVIEWS.get((jid, cid)) or {"state": "none"}

@app.get("/api/jobs/{jid}/chapters")
def job_chapters(jid: str, lang: str = "en"):
    """YouTube chapters for the full video, from the talking points (made first if needed, using the AI model)."""
    from . import longform
    try: return longform.chapters(jid, lang)
    except FileNotFoundError: raise HTTPException(404, "No such video")

class BestOfReq(BaseModel):
    order: str = "time"             # time or score
    max_secs: int = 600
    ids: list[int] | None = None

@app.post("/api/jobs/{jid}/bestof")
def job_bestof(jid: str, b: BestOfReq):
    from . import longform
    try: return longform.bestof(jid, "score" if b.order == "score" else "time", max(60, min(3600, b.max_secs)), set(b.ids) if b.ids else None)
    except ValueError as e: raise HTTPException(400, str(e))

@app.get("/api/jobs/{jid}/bestof")
def job_bestof_status(jid: str):
    from . import longform
    return longform.bestof_status(jid)

class CoverReq(BaseModel):
    t: float | None = None          # frame time in the source video; None = pick the best frame
    text: str | None = None         # None = the hook or the start of the title
    pos: str = "top"
    style: str = "lime"
    upper: bool = True

@app.post("/api/jobs/{jid}/clips/{cid}/cover")
def clip_cover(jid: str, cid: int, r: CoverReq):
    """Make the clip's cover picture (thumbnail) and return where it is."""
    from . import cover
    if r.pos not in ("top", "middle", "bottom") or r.style not in cover.STYLES: raise HTTPException(400, "Unknown position or style")
    try: f, t = cover.make(jid, cid, r.t, r.text, r.pos, r.style, r.upper)
    except StopIteration: raise HTTPException(404, "No such clip")
    except ValueError as e: raise HTTPException(400, str(e))
    return {"file": f, "t": t, "url": f"/files/{jid}/{f}"}

class ClipBatch(BaseModel):
    ids: list[int]
    action: str                      # keep, unkeep, render, delete, look
    look: dict | None = None         # for "look": shape, jumpcut, jc_gap, jc_fillers, hook, hook_text, broll
    captions: dict | None = None     # for "look": style, emph, emoji, cap_lang
    render: bool = False             # for "look": re-render afterwards

LOOK_KEYS = ("shape", "jumpcut", "jc_gap", "jc_fillers", "hook", "hook_text", "broll")
CAP_KEYS = ("style", "emph", "emoji", "cap_lang", "size", "pos", "hi", "upper", "per")

@app.post("/api/jobs/{jid}/batch")
def clip_batch(jid: str, b: ClipBatch):
    """One action on many clips at once. Returns how many clips it touched."""
    job = jobs.load(jid); have = {c["id"] for c in job["clips"]}
    ids = [i for i in dict.fromkeys(b.ids) if i in have]
    if not ids: raise HTTPException(400, "No clips selected")
    if b.action == "delete":
        done = 0
        for cid in ids:
            try: delete_clip(jid, cid); done += 1
            except HTTPException: pass
        return {"done": done, "of": len(ids)}
    if b.action in ("keep", "unkeep"):
        on = b.action == "keep"
        def f(j):
            for c in j["clips"]:
                if c["id"] in ids: c["approved"] = on
        job = jobs.update(jid, f)
        for cid in ids: learn.log_event(job.get("project"), jid, _clip(job, cid), "keep_on" if on else "keep_off")
        return {"done": len(ids), "of": len(ids)}
    if b.action == "look":
        lk = {k: v for k, v in (b.look or {}).items() if k in LOOK_KEYS}
        cp = {k: v for k, v in (b.captions or {}).items() if k in CAP_KEYS}
        def f(j):
            for c in j["clips"]:
                if c["id"] not in ids: continue
                ed = c.setdefault("edit", {})
                if lk: ed["look"] = {**(ed.get("look") or {}), **lk}
                if cp: ed["captions"] = {**(ed.get("captions") or {}), **cp}
        jobs.update(jid, f)
        if not b.render: return {"done": len(ids), "of": len(ids)}
    if b.action in ("render", "look"):
        if jobs.load(jid)["state"] in ("running", "queued"): raise HTTPException(400, "Wait for the video to finish first")
        q = []
        def f(j):
            for c in j["clips"]:
                if c["id"] in ids and c.get("approved", True) and c["status"] not in ("queued", "rendering"):
                    c["status"] = "queued"; q.append(c["id"])
        jobs.update(jid, f)
        if q: jobs.rerender(jid, q)
        return {"done": len(q), "of": len(ids)}
    raise HTTPException(400, "Unknown action")

@app.get("/api/jobs/{jid}/zip")
def clips_zip(jid: str, ids: str = ""):
    """The chosen rendered clips (and their subtitle files) as one zip download."""
    import io, zipfile
    from fastapi.responses import StreamingResponse
    job = jobs.load(jid); want = {int(x) for x in ids.split(",") if x.strip().isdigit()}
    buf = io.BytesIO(); n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for c in job["clips"]:
            if want and c["id"] not in want: continue
            if c.get("status") != "done" or not c.get("file"): continue
            f = jobs.JOBS / jid / c["file"]
            if not f.exists(): continue
            safe = re.sub(r"[^\w\- ]+", "", (c.get("title") or "")).strip()[:50] or f"clip{c['id']}"
            z.write(f, f"{c['id']:02d} {safe}.mp4"); n += 1
            if f.with_suffix(".srt").exists(): z.write(f.with_suffix(".srt"), f"{c['id']:02d} {safe}.srt")
            cv = jobs.JOBS / jid / ((c.get("cover") or {}).get("file") or "-")
            if cv.is_file(): z.write(cv, f"{c['id']:02d} {safe} cover.jpg")
    if not n: raise HTTPException(400, "None of these clips is rendered yet")
    buf.seek(0)
    name = re.sub(r"[^\w\- ]+", "", job.get("title") or "clips").strip()[:40] or "clips"
    return StreamingResponse(buf, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name} clips.zip"'})

@app.delete("/api/jobs/{jid}/clips/{cid}")
def delete_clip(jid: str, cid: int):
    if jobs.load(jid)["state"] in ("running", "queued"): raise HTTPException(400, "Wait for the video to finish or cancel it first")
    files = []
    def f(j):
        c = _clip(j, cid)
        if c["status"] in ("queued", "rendering"): raise HTTPException(400, "This clip is rendering. Try again when it finishes")
        learn.log_event(j.get("project"), jid, c, "delete")
        if c.get("file"): files.append(c["file"])
        j["clips"] = [x for x in j["clips"] if x["id"] != cid]
    jobs.update(jid, f)
    d = JOBS / jid / "clips"
    for name in files + [f"clip{cid}.srt", f"clip{cid}.ass", f"clip{cid}.jpg"]:
        (JOBS / jid / name if "/" in name else d / name).unlink(missing_ok=True)
    try: extras.write_otio(jobs.load(jid), JOBS / jid)
    except Exception: pass
    return {"ok": True}

class Vote(BaseModel):
    v: int

@app.post("/api/jobs/{jid}/clips/{cid}/vote")
def vote_clip(jid: str, cid: int, b: Vote):
    v = 1 if b.v > 0 else (-1 if b.v < 0 else 0)
    job = jobs.update(jid, lambda j: _clip(j, cid).update(vote=v))
    if v: learn.log_event(job.get("project"), jid, _clip(job, cid), "up" if v > 0 else "down")
    return {"vote": v}

# ---------- clip comments (Quick review) ----------
class ClipNote(BaseModel):
    text: str = ""

@app.post("/api/jobs/{jid}/clips/{cid}/note")
def clip_note(jid: str, cid: int, b: ClipNote):
    """Save what is wrong with a clip. Clipsurge learns from it; nothing is changed in the clip yet."""
    from . import feedback
    text = b.text.strip()[:500]
    job = jobs.update(jid, lambda j: _clip(j, cid).update(note=text))
    rec = feedback.record(job.get("project"), jid, _clip(job, cid), text) if text else None
    kinds = (rec or {}).get("kinds", [])
    return {"note": text, "kinds": kinds, "labels": [feedback.KINDS[k][0] for k in kinds],
            "can_redo": bool(text) and (bool(set(kinds) & feedback.TIMING) or bool(llm.model_id("rating")))}

@app.post("/api/jobs/{jid}/clips/{cid}/redo")
def clip_redo(jid: str, cid: int, b: ClipNote):
    from . import feedback
    try: return feedback.redo(jid, cid, b.text or None)
    except (KeyError, FileNotFoundError): raise HTTPException(404, "Clip not found")
    except ValueError as e: raise HTTPException(400, str(e))

@app.post("/api/jobs/{jid}/clips/{cid}/redo/undo")
def clip_redo_undo(jid: str, cid: int):
    from . import feedback
    try: return feedback.undo(jid, cid)
    except ValueError as e: raise HTTPException(400, str(e))

# ---------- learning + community ----------
@app.get("/api/learning")
def learning_status(project: str = ""): return learn.status(project or None)

@app.post("/api/learning/reset")
def learning_reset(): learn.reset(); return learn.status()

@app.get("/api/learning/export")
def learning_export(kind: str = "backup"):
    from fastapi.responses import Response
    if kind not in ("backup", "shareable"): raise HTTPException(400, "kind must be backup or shareable")
    body = json.dumps(learn.export_bundle(kind), ensure_ascii=False, indent=1)
    return Response(body, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="clipsurge-learning-{kind}-{datetime.date.today()}.json"'})

@app.post("/api/learning/import")
async def learning_import(request: Request):
    try: return learn.import_bundle(await request.json())
    except ValueError as e: raise HTTPException(400, str(e))
    except Exception: raise HTTPException(400, "Could not read that file")

@app.post("/api/learning/open-folder")
def learning_open_folder():
    import os
    try: from . import osx; osx.reveal(learn.DIR); return {"ok": True}
    except Exception as e: raise HTTPException(400, f"Could not open the folder: {e}")

@app.get("/api/learning/preview")
def learning_preview():
    p, _ = learn.payload()
    return {"count": len(p["records"]), "sample": p["records"][:5], "fields": p["features"], "owner": p["owner"][:12] + "...", "url": learn.cfg()["url"]}

def _net(fn):
    try: return fn()
    except HTTPException: raise
    except Exception as e: raise HTTPException(400, f"{type(e).__name__}: {str(e)[:160]}")

@app.post("/api/learning/contribute")
def learning_contribute(): return _net(learn.contribute)

@app.post("/api/learning/pull")
def learning_pull(): return _net(learn.pull)

@app.post("/api/learning/forget")
def learning_forget(): return _net(learn.forget)

@app.post("/api/jobs/{jid}/render")
def render_all(jid: str):
    """Render only clips that never rendered or failed. Never touches finished or running ones."""
    ids = []
    def f(j):
        for c in j["clips"]:
            if c["approved"] and c["status"] in ("pending", "error"):
                c["status"] = "queued"; ids.append(c["id"])
    jobs.update(jid, f)
    if ids: jobs.rerender(jid, ids)
    return {"queued": ids}

@app.post("/api/jobs/{jid}/rerender-all")
def rerender_all(jid: str):
    ids = []
    def f(j):
        for c in j["clips"]:
            if c["approved"] and c["status"] not in ("queued", "rendering"):
                c["status"] = "queued"; ids.append(c["id"])
    jobs.update(jid, f)
    if ids: jobs.rerender(jid, ids)
    return {"queued": ids}

class WebcamIn(BaseModel):
    box: list[float] | None = None      # [x1, y1, x2, y2] fractions; None = no webcam
    auto: bool = False                  # forget the hand-drawn box and detect again next render

@app.post("/api/jobs/{jid}/webcam")
def set_webcam(jid: str, b: WebcamIn):
    if b.auto:
        jobs.update(jid, lambda j: j.pop("webcam", None)); return {"webcam": None}
    if b.box is not None and len(b.box) != 4: raise HTTPException(400, "box needs 4 numbers")
    try: return jobs.public(jobs.set_webcam(jid, b.box))["webcam"]
    except ValueError as e: raise HTTPException(400, str(e))

class RedoIn(BaseModel):
    step: int
    through_end: bool = False

@app.post("/api/jobs/{jid}/redo")
def redo_step(jid: str, body: RedoIn):
    if not 0 <= body.step <= 4: raise HTTPException(400, "unknown step")
    try: return jobs.public(jobs.redo(jid, body.step, body.through_end))
    except RuntimeError as e: raise HTTPException(400, str(e))

class OverrideIn(BaseModel):
    enabled: bool
    brief: dict | None = None
    settings: dict | None = None

@app.post("/api/jobs/{jid}/override")
def set_override(jid: str, body: OverrideIn):
    """Turn per-video goals/settings on (they beat the project) or off (follow the project again)."""
    return jobs.public(jobs.set_override(jid, body.enabled, body.brief, body.settings))

@app.post("/api/jobs/{jid}/narration")
def set_job_narration(jid: str, body: dict):
    """Per-video narration choices (on, title_caption, voice, vol). Missing keys fall back to Settings."""
    keep = {k: body[k] for k in ("on", "title_caption", "voice", "vol") if body.get(k) not in (None, "")}
    jobs.update(jid, lambda j: j.setdefault("settings", {}).__setitem__("narration", keep))
    return {"narration": keep}

class NewClip(BaseModel):
    start: float
    end: float
    title: str = "Custom clip"
    edit: dict | None = None      # optional crop / caption choices made while marking the clip

@app.get("/api/jobs/{jid}/search")
def search(jid: str, q: str):
    job = jobs.load(jid)
    tr = analyze.load_transcript(JOBS / jid / "transcript.json")
    st = job["settings"]
    return extras.search(tr, q, float(st["minlen"]), float(st["maxlen"]))

@app.post("/api/jobs/{jid}/clips")
def add_clip(jid: str, n: NewClip):
    cid = []
    def f(j):
        i = max([c["id"] for c in j["clips"]] + [0]) + 1; cid.append(i)
        j["clips"].append({"id": i, "start": n.start, "end": n.end, "score": 0, "title": n.title,
                           "tags": [], "text": "", "approved": True, "status": "queued",
                           **({"edit": n.edit} if n.edit else {})})
    jobs.update(jid, f); jobs.rerender(jid, cid); return {"id": cid[0]}

class Sched(BaseModel):
    when: str

@app.post("/api/jobs/{jid}/clips/{cid}/schedule")
def schedule(jid: str, cid: int, s: Sched):
    try:
        j = jobs.load(jid); learn.log_event(j.get("project"), jid, _clip(j, cid), "schedule")
    except Exception: pass
    extras.sched_add(jid, cid, datetime.datetime.fromisoformat(s.when).timestamp())
    return extras.sched_list()

@app.get("/api/schedule")
def sched(): return extras.sched_list()

# ---- Tools: scheduler
def _sched_rows():
    items = extras.sched_ensure_ids(extras.sched_list()); jb = {}; rows = []
    for i in items:
        try: j = jb.get(i["job"]) or jb.setdefault(i["job"], jobs.load(i["job"]))
        except Exception: j = None
        c = next((x for x in (j or {}).get("clips", []) if x["id"] == i["clip"]), None)
        rows.append({**i, "title": (c or {}).get("title") or f"Clip #{i['clip']}", "video": (j or {}).get("title") or "", "project": (j or {}).get("project"), "gone": c is None, "dur": round(c["end"] - c["start"]) if c else 0})
    return sorted(rows, key=lambda r: r["when"])

@app.get("/api/tools/schedule")
def tools_sched():
    taken = {(i["job"], i["clip"]) for i in extras.sched_list() if i["state"] in ("waiting", "uploading")}
    names = {p["id"]: p.get("name") or p["id"] for p in projects.all_projects()}; tree = {}
    for j in jobs.list_jobs():
        cl = [{"id": c["id"], "title": c.get("title") or f"Clip #{c['id']}", "dur": round(c["end"] - c["start"]), "score": c.get("score"), "posted": bool(c.get("youtube")), "scheduled": (j["id"], c["id"]) in taken}
              for c in j.get("clips", []) if c.get("status") == "done" and c.get("file") and c.get("approved", True)]
        if not cl: continue
        pid = j.get("project") or "inbox"
        P = tree.setdefault(pid, {"id": pid, "name": names.get(pid, pid), "videos": []})
        P["videos"].append({"id": j["id"], "title": j.get("title") or j["id"], "clips": cl, "has_thumb": bool(j.get("video"))})
    avail = sorted(tree.values(), key=lambda p: -len(p["videos"]))
    yt = youtube.state(); L = None
    try:
        from . import competitors
        L = (competitors._load().get("learned") or {}).get("best_times")
    except Exception: pass
    return {"items": _sched_rows(), "projects": avail, "youtube": bool(yt.get("connected")), "privacy": settings.get()["youtube"]["privacy"], "best_times": L or [], "limits": {"daily": extras.DAILY_MAX, "gap_min": extras.MIN_GAP // 60}, "now": datetime.datetime.now().timestamp()}

class SchedIn(BaseModel):
    job: str
    clip: int
    when: str

@app.post("/api/tools/schedule")
def tools_sched_add(s: SchedIn):
    if not youtube.state().get("connected"): raise HTTPException(400, "Connect YouTube first (Settings, Accounts)")
    try: ts = datetime.datetime.fromisoformat(s.when).timestamp()
    except Exception: raise HTTPException(400, "That date and time is not valid")
    if ts <= datetime.datetime.now().timestamp() + 30: raise HTTPException(400, "Pick a time in the future")
    try:
        j = jobs.load(s.job); learn.log_event(j.get("project"), s.job, _clip(j, s.clip), "schedule")
    except Exception: pass
    try: return extras.sched_add(s.job, s.clip, ts)
    except ValueError as e: raise HTTPException(400, str(e))

class SchedMove(BaseModel):
    when: str

@app.post("/api/tools/schedule/{sid}/move")
def tools_sched_move(sid: str, s: SchedMove):
    try: ts = datetime.datetime.fromisoformat(s.when).timestamp()
    except Exception: raise HTTPException(400, "That date and time is not valid")
    if ts <= datetime.datetime.now().timestamp() + 30: raise HTTPException(400, "Pick a time in the future")
    try: return extras.sched_move(sid, ts)
    except KeyError: raise HTTPException(404, "Not found")
    except ValueError as e: raise HTTPException(400, str(e))

@app.post("/api/tools/schedule/{sid}/retry")
def tools_sched_retry(sid: str):
    try: return extras.sched_move(sid, datetime.datetime.now().timestamp() + 5)
    except KeyError: raise HTTPException(404, "Not found")
    except ValueError as e: raise HTTPException(400, str(e))

@app.delete("/api/tools/schedule/{sid}")
def tools_sched_del(sid: str):
    try: extras.sched_cancel(sid); return {"ok": True}
    except KeyError: raise HTTPException(404, "Not found")
    except ValueError as e: raise HTTPException(400, str(e))

# ---- Tools: clip browser + title lab (experimental)
@app.get("/api/tools/clips")
def tools_clips():
    names = {p["id"]: p.get("name") or p["id"] for p in projects.all_projects()}; tree = {}
    for j in jobs.list_jobs():
        cl = [{"id": c["id"], "title": c.get("title") or f"Clip #{c['id']}", "dur": round(c["end"] - c["start"])} for c in j.get("clips", []) if c.get("status") == "done" and c.get("file")]
        if not cl: continue
        pid = j.get("project") or "inbox"
        tree.setdefault(pid, {"id": pid, "name": names.get(pid, pid), "videos": []})["videos"].append({"id": j["id"], "title": j.get("title") or j["id"], "clips": cl})
    return {"projects": sorted(tree.values(), key=lambda p: p["name"].lower())}

class TitleIn(BaseModel):
    job: str
    clip: int
    n: int = 6

@app.post("/api/tools/titles")
def tools_titles(b: TitleIn):
    from . import titles
    try: return titles.suggest(b.job, b.clip, max(3, min(10, b.n)))
    except KeyError: raise HTTPException(404, "Clip not found")
    except Exception as e: raise HTTPException(500, f"Could not make suggestions: {str(e)[:100]}")

# ---- Tools: results, cross-post kit, trend match (experimental)
@app.get("/api/tools/results")
def tools_results():
    from . import toolsx; return toolsx.results()

class KitIn(BaseModel):
    job: str
    clips: list[int]

@app.post("/api/tools/crosspost")
def tools_crosspost(b: KitIn):
    from . import toolsx
    if not b.clips: raise HTTPException(400, "Pick at least one clip")
    r = toolsx.build(b.job, b.clips[:30])
    if not r["clips"]: raise HTTPException(400, "None of those clips has a finished video file")
    return r

class OpenIn(BaseModel):
    path: str

@app.post("/api/tools/open")
def tools_open(b: OpenIn):
    import os
    p = Path(b.path).resolve()
    if not str(p).startswith(str((DATA / "exports").resolve())): raise HTTPException(400, "Only export folders can be opened")
    from . import osx; osx.open_file(p); return {"ok": True}

class HuntReq(BaseModel):
    topic: str = ""
    kind: str = "memes"
    cc_only: bool = True
    form: str = "shorts"

@app.post("/api/tools/reshare/hunt")
def reshare_hunt(b: HuntReq):
    from . import reshare
    try: return reshare.hunt(b.topic, b.kind, b.cc_only, form="videos" if b.form == "videos" else "shorts")
    except Exception as e: raise HTTPException(502, f"YouTube search failed: {type(e).__name__}")

class ReshareReq(BaseModel):
    item: dict
    project: str
    ack: bool = False

@app.post("/api/tools/reshare")
def reshare_start(b: ReshareReq):
    from . import reshare
    if not b.item.get("cc") and not b.ack:
        raise HTTPException(409, "This video has no reuse license. Confirm that you have the creator's permission first.")
    try: j = reshare.start(b.item, b.project)
    except ValueError as e: raise HTTPException(400, str(e))
    return {"id": j["id"], "project": b.project, "credit": reshare.credit_of(b.item)}

@app.get("/api/tools/trend/words")
def tools_trend_words():
    from . import toolsx; return toolsx.trend_words()

class TrendIn(BaseModel):
    words: list[str]

@app.post("/api/tools/trend")
def tools_trend(b: TrendIn):
    from . import toolsx; return toolsx.trend_match(b.words)

# ---- Tools: branding kit (experimental)
@app.get("/api/tools/brand")
def brand_get():
    from . import brand; return brand.cfg()

class BrandIn(BaseModel):
    enabled: bool | None = None
    kind: str | None = None
    text: str | None = None
    pos: str | None = None
    size: int | None = None
    opacity: int | None = None
    ad_on: bool | None = None
    ad_mode: str | None = None
    ad_pick: str | None = None
    ad_min: int | None = None

@app.post("/api/tools/brand")
def brand_set(b: BrandIn):
    from . import brand
    try: return brand.update(b.model_dump(exclude_none=True))
    except Exception as e: raise HTTPException(400, f"Could not save: {str(e)[:100]}")

@app.post("/api/tools/brand/logo")
async def brand_logo(file: UploadFile = File(...)):
    from . import brand
    try: return brand.set_logo(await file.read())
    except ValueError as e: raise HTTPException(400, str(e))

@app.post("/api/tools/brand/bumper/{which}")
def brand_bumper(which: str, file: UploadFile = File(...)):
    from . import brand
    with TemporaryDirectory(dir=_upload_root()) as folder:
        dst = Path(folder) / "bumper.mp4"
        with dst.open("wb") as stream:
            shutil.copyfileobj(file.file, stream)
        try:
            return brand.set_bumper(which, dst)
        except ValueError as exc:
            raise HTTPException(400, str(exc))


@app.post("/api/tools/brand/ad")
def brand_ad(file: UploadFile = File(...)):
    from . import brand
    with TemporaryDirectory(dir=_upload_root()) as folder:
        dst = Path(folder) / "ad.mp4"
        with dst.open("wb") as stream:
            shutil.copyfileobj(file.file, stream)
        try:
            return brand.add_ad(dst, file.filename or "Ad")
        except ValueError as exc:
            raise HTTPException(400, str(exc))


@app.delete("/api/tools/brand/ad/{aid}")
def brand_ad_del(aid: str):
    from . import brand; return brand.remove_ad(aid)

@app.delete("/api/tools/brand/{what}")
def brand_remove(what: str):
    from . import brand; return brand.remove(what)

@app.get("/api/tools/brand/preview")
def brand_preview(job: str = "", clip: int = 0, t: int = 0):
    from . import brand
    import tempfile
    if not job:
        for j in jobs.list_jobs():
            c = next((c for c in j.get("clips", []) if c.get("file") and c.get("status") == "done"), None)
            if c: job, clip = j["id"], c["id"]; break
    if not job: raise HTTPException(404, "No clip to preview on")
    c = _clip(jobs.load(job), clip); jpg = (JOBS / job / c["file"]).with_suffix(".jpg")
    if not jpg.exists(): clip_poster(job, clip)
    out = Path(tempfile.gettempdir()) / f"brand_prev_{abs(hash((job, clip, t)))}.jpg"
    try: brand.preview(jpg, out)
    except Exception as e: raise HTTPException(400, str(e)[:100])
    return FileResponse(out, headers={"Cache-Control": "no-store"})

# ---- Tools: source watcher (experimental)
@app.get("/api/tools/watch")
def watch_view():
    from . import watcher; return watcher.view()

class WatchIn(BaseModel):
    q: str
    project: str
    min_minutes: float = 5
    max_hours: float = 4

@app.post("/api/tools/watch")
def watch_add(b: WatchIn):
    from . import watcher
    try: watcher.add(b.q, b.project, b.min_minutes, b.max_hours)
    except ValueError as e: raise HTTPException(400, str(e))
    return watcher.view()

@app.post("/api/tools/watch/check")
def watch_check():
    from . import watcher
    threading.Thread(target=lambda: watcher.check_all(True), daemon=True).start(); return {"ok": True}

class WatchPause(BaseModel):
    paused: bool

@app.post("/api/tools/watch/{wid}/pause")
def watch_pause(wid: str, b: WatchPause):
    from . import watcher
    watcher.pause(wid, b.paused); return watcher.view()

@app.delete("/api/tools/watch/{wid}")
def watch_del(wid: str):
    from . import watcher
    watcher.remove(wid); return watcher.view()

# ---- Tools: competitors (experimental)
@app.get("/api/tools/competitors")
def comp_view():
    from . import competitors; return competitors.view()

@app.post("/api/tools/competitors/refresh")
def comp_refresh(find: bool = False, topics: str = ""):
    from . import competitors
    if not competitors.refresh(find, topics): raise HTTPException(409, "Already working on it")
    used, left = competitors.split_topics(topics)
    return {**competitors.view(), "topics_used": used, "topics_left": left, "max_topics": competitors.MAX_TOPICS}

class CompIn(BaseModel):
    q: str

@app.post("/api/tools/competitors/add")
def comp_add(b: CompIn):
    from . import competitors
    try: competitors.add(b.q)
    except ValueError as e: raise HTTPException(400, str(e))
    except Exception as e: raise HTTPException(400, f"YouTube said no: {str(e)[:120]}")
    competitors.refresh(False); return competitors.view()

@app.post("/api/tools/competitors/{cid}/accept")
def comp_accept(cid: str):
    from . import competitors
    competitors.promote(cid); competitors.refresh(False); return competitors.view()

@app.delete("/api/tools/competitors/{cid}")
def comp_remove(cid: str):
    from . import competitors
    competitors.remove(cid); return competitors.view()

class UseIn(BaseModel):
    on: bool
    which: str = "words"

@app.post("/api/tools/competitors/use")
def comp_use(b: UseIn):
    from . import competitors
    competitors.set_use(b.on, b.which); return competitors.view()

@app.get("/api/youtube")
def yt_state(): return youtube.state()

class YtClientIn(BaseModel):
    json_text: str | None = None
    client_id: str | None = None
    client_secret: str | None = None

@app.post("/api/youtube/client")
def yt_client(body: YtClientIn):
    try: youtube.save_client(body.json_text, body.client_id, body.client_secret)
    except ValueError as e: raise HTTPException(400, str(e))
    return youtube.state()

@app.post("/api/youtube/disconnect")
def yt_disconnect(forget_client: bool = False):
    youtube.disconnect(forget_client); return youtube.state()

@app.post("/api/youtube/connect")
def yt_connect():
    try: youtube.connect()
    except Exception as e: raise HTTPException(400, str(e))
    return youtube.state()

class UploadBody(BaseModel):
    platform: str | None = None
    risk_ok: bool = False        # the user confirmed "I understand and proceed at my own risk"
    ack_rules: bool = False      # the user confirmed they read the platform rules
    title: str | None = None
    tags: list[str] | None = None
    description: str | None = None
    privacy: str | None = None

class ChatIn(BaseModel):
    scope: str                      # "project" or "video"
    id: str
    clip: int | None = None         # optional clip to focus on
    messages: list[dict]

@app.get("/api/chat/tips")
def chat_tips(scope: str, id: str):
    from . import agent
    return {"tips": agent.tips(scope, id)}

@app.post("/api/chat")
def chat(b: ChatIn):
    """Ask the connected AI model about a project or video. Streams plain text."""
    if b.scope not in ("project", "video", "general"): raise HTTPException(400, "unknown scope")
    try: system = assist.build(b.scope, b.id, b.clip)
    except Exception as e: raise HTTPException(404, "Could not read that project or video")
    msgs = [{"role": "system", "content": system}]
    for m in b.messages[-12:]:
        if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip():
            msgs.append({"role": m["role"], "content": str(m["content"])[:4000]})
    if len(msgs) < 2 or msgs[-1]["role"] != "user": raise HTTPException(400, "Ask a question first")
    return StreamingResponse(assist.answer(b.scope, b.id, b.clip, [m for m in msgs if m["role"] != "system"]), media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@app.get("/api/platforms")
def platforms_info():
    return {**platforms.public(), "tiktok": tiktok.state(), "youtube": youtube.state()}

@app.get("/api/platforms/{p}/risk")
def platform_risk(p: str):
    if p not in platforms.PLATFORMS: raise HTTPException(404, "unknown platform")
    return platforms.risk(p)

@app.post("/api/platforms/{p}/ack")
def platform_ack(p: str):
    try: platforms.acknowledge(p)
    except KeyError: raise HTTPException(404, "unknown platform")
    return platforms.risk(p)

class TikTokClient(BaseModel):
    client_key: str = ""
    client_secret: str = ""

@app.get("/api/tiktok")
def tt_state(): return tiktok.state()

@app.post("/api/tiktok/client")
def tt_client(b: TikTokClient):
    try: tiktok.save_client(b.client_key, b.client_secret)
    except ValueError as e: raise HTTPException(400, str(e))
    return tiktok.state()

@app.post("/api/tiktok/connect")
def tt_connect():
    try: tiktok.connect()
    except Exception as e: raise HTTPException(400, f"{e}")
    return tiktok.state()

@app.post("/api/tiktok/disconnect")
def tt_disconnect(forget_client: bool = False):
    tiktok.disconnect(forget_client); return tiktok.state()

@app.get("/api/insights")
def insights_report(refresh: bool = False):
    insights.refresh(force=refresh)
    a = insights.analyse()
    a["youtube"] = youtube.state(); a["busy"] = insights._busy["stats"]; a["fetched"] = insights._load().get("fetched", 0)
    return a

@app.get("/api/insights/trending")
def insights_trending(topic: str, force: bool = False):
    return insights.trending(topic, force=force, wait=False)

@app.get("/api/jobs/{jid}/clips/{cid}/tags")
def clip_tags(jid: str, cid: int):
    _clip(jobs.load(jid), cid)
    return insights.suggest(jid, cid, wait=False)

@app.post("/api/jobs/{jid}/clips/{cid}/upload")
def upload_clip(jid: str, cid: int, privacy: str = "", body: UploadBody | None = None):
    body = body or UploadBody()
    platform = body.platform or "youtube"
    if platform not in ("youtube", "tiktok"): raise HTTPException(400, "unknown platform")
    privacy = body.privacy or privacy or settings.get()["youtube"]["privacy"]
    c = _clip(jobs.load(jid), cid)
    if not c.get("file"): raise HTTPException(404, "render the clip first")
    if any(u["jid"] == jid and u["cid"] == cid and u["state"] in ("queued", "uploading") and (u.get("platform") or "youtube") == platform for u in transfers.list_uploads()):
        raise HTTPException(400, "This clip is already uploading")
    if platform == "tiktok" and not tiktok.state()["connected"]:
        raise HTTPException(400, "TikTok is not connected. Sign in under Settings > Accounts.")
    rk = platforms.risk(platform)                       # rules and risk: never post past a warning without the user saying so
    if rk["needs_ack"] and not body.ack_rules: raise HTTPException(409, {"need": "ack", "risk": rk})
    if rk["level"] in ("warn", "high") and not body.risk_ok: raise HTTPException(409, {"need": "risk", "risk": rk})
    if body.ack_rules: platforms.acknowledge(platform)
    tags = body.tags if body.tags is not None else c.get("tags")
    title = (body.title or c["title"] or "Clip").strip()
    desc = body.description
    if desc is None and body.tags is not None:
        hs = ["#" + t.lstrip("#").replace(" ", "") for t in body.tags[:3] if t.strip()]
        desc = title + ("\n\n" + " ".join(hs) if hs else "")
    j = jobs.load(jid); st = j.get("settings") or {}
    meta = {"dur": round(max(0, (c.get("end") or 0) - (c.get("start") or 0)), 1), "score": c.get("score"),
            "layout": c.get("layout_used"), "mode": st.get("mode"), "tags": [t.lstrip("#") for t in (tags or [])],
            "project": j.get("project"), "source": j.get("title"), "captions": st.get("captions"),
            "narration": bool(((c.get("edit") or {}).get("narration") or st.get("narration") or {}).get("enabled"))}
    try: learn.log_event(j.get("project"), jid, c, "upload")
    except Exception: pass
    return transfers.start_upload(jid, cid, title, c["file"], privacy, tags, desc, meta, platform)

@app.get("/api/uploads")
def uploads_list(): return transfers.list_uploads()

@app.post("/api/uploads/{uid}/cancel")
def upload_cancel(uid: str): return transfers.cancel(uid)

@app.delete("/api/uploads")
def uploads_clear(uid: str | None = None):
    transfers.clear(uid); return {"ok": True}

class ClipDl(BaseModel):
    jid: str
    cid: int
    kind: str = "mp4"

@app.post("/api/downloads/clip")
def log_dl(b: ClipDl):
    try:
        c = _clip(jobs.load(b.jid), b.cid)
        f = JOBS / b.jid / (c.get("file") or "")
        transfers.log_clip_download(b.jid, b.cid, c.get("title"), b.kind, f.stat().st_size if f.is_file() else 0)
    except Exception: pass
    return {"ok": True}

@app.delete("/api/downloads/video/{jid}")
def dl_delete_video(jid: str):
    """Delete the downloaded source video of one video to free disk space. Clips and the transcript stay."""
    return {"freed": _drop_source(jid)}

@app.delete("/api/downloads/videos")
def dl_delete_all_videos():
    n = 0
    for j in jobs.list_jobs():
        try: n += _drop_source(j["id"])
        except HTTPException: pass
    return {"freed": n}

def _drop_source(jid):
    j = jobs.load(jid)
    if j["state"] in ("running", "queued"): raise HTTPException(400, "Wait for this video to finish first")
    freed = 0
    try: from . import remote; freed += remote.clean(jid)      # Save space pieces: fetched again when needed
    except Exception: pass
    for name in (j.get("video"), "audio.wav"):
        p = JOBS / jid / name if name and not Path(name).is_absolute() else None
        if p and p.resolve().is_relative_to((JOBS / jid).resolve()) and p.is_file():
            try: freed += p.stat().st_size; p.unlink()
            except OSError: raise HTTPException(400, "The file is in use. Try again in a moment.")
    return freed

@app.delete("/api/downloads")
def dl_clear(): transfers.clear_downloads(); return {"ok": True}

@app.get("/api/downloads")
def dl_list():
    vids = []
    for j in jobs.list_jobs():
        if not j.get("video"): continue
        f = JOBS / j["id"] / j["video"]
        if not f.is_file(): continue
        vids.append({"id": j["id"], "title": j.get("title"), "project": j.get("project"), "source": j.get("source"),
                     "size": f.stat().st_size if f.is_file() else 0, "t": f.stat().st_mtime if f.is_file() else 0})
    return {"videos": sorted(vids, key=lambda v: -v["t"]), "clips": transfers.clips_downloaded()}

@app.post("/api/obs/start")
def obs_start():
    try: extras.obs_start()
    except Exception as e:
        raise HTTPException(400, f"OBS not reachable ({type(e).__name__}). Open OBS and enable "
                                 "Tools > WebSocket Server Settings.")
    return {"recording": True}

@app.post("/api/obs/stop")
def obs_stop(mode: str = "auto", count: int = 5, project: str = "inbox"):
    try: path = extras.obs_stop()
    except Exception as e: raise HTTPException(400, f"{type(e).__name__}: {e}")
    try: return jobs.create(path, {"mode": mode, "count": count}, project)
    except ValueError as e: raise HTTPException(400, str(e))

@app.get("/api/jobs/{jid}/outline")
def outline_get(jid: str, lang: str = "en", start: bool = True):
    try: return outline.status(jid, lang, start)
    except FileNotFoundError: raise HTTPException(404, "No such video")

@app.post("/api/jobs/{jid}/outline/redo")
def outline_redo(jid: str, lang: str = "en"):
    try: return outline.redo(jid, lang if lang in ("en", "ar") else "en")
    except FileNotFoundError: raise HTTPException(404, "No such video")

@app.api_route("/api/jobs/{jid}/source-video", methods=["GET", "HEAD"])
def source_video(jid: str):
    """Serve only the current source registered for this job."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", jid):
        raise HTTPException(404)
    try:
        job = jobs.load(jid)
    except FileNotFoundError:
        raise HTTPException(404)
    name = job.get("video")
    if not name:
        raise HTTPException(404)
    job_dir = (JOBS / jid).resolve()
    source = (job_dir / name).resolve()
    if not source.is_relative_to(job_dir):
        try:
            original = analyze.checked_source(job_dir)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, ValueError, KeyError, TypeError):
            raise HTTPException(404)
        if source != original:
            raise HTTPException(404)
    if not source.is_file():
        raise HTTPException(404)
    return FileResponse(source)


@app.get("/files/{jid}/{path:path}")
def files(jid: str, path: str):
    p = (JOBS / jid / path).resolve()
    if JOBS.resolve() not in p.parents or not p.is_file(): raise HTTPException(404)
    return FileResponse(p)   # supports range requests, so seeking/playback is stable

class _Fresh(StaticFiles):
    """The app's own pages are always re-checked, so an update shows up without a hard refresh."""
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r

app.mount("/", _Fresh(directory=WEB, html=True), name="web")

if __name__ == "__main__":
    import uvicorn
    import os
    try: models.resume_after_restart()
    except Exception: pass
    try: insights.start_background()
    except Exception: pass
    try: learn.start_background()
    except Exception: pass
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("CLIPSURGE_PORT") or 8420))
