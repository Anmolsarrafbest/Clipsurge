# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Render check that runs on any OS (used by CI on Windows, macOS and Linux): makes a test video with ffmpeg, renders
clips with captions in several shapes, jump cuts, key words, emoji, a hook and an Arabic line, then a cover picture.
No speech model, no AI model, no network.  python tests/smoke_render.py"""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="clipsurge_smoke_"))
os.environ["CLIPSURGE_DATA"] = str(TMP / "data")
from clipsurge import render, fx, osx, cover, jobs
from clipsurge.config import FFMPEG, FFPROBE
ok = True
def check(name, cond, extra=""):
    global ok
    ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else "")); sys.stdout.flush()

print("platform:", sys.platform, "| ffmpeg:", FFMPEG, "| fonts:", {k: bool(osx.font(k)) for k in ("bold", "black", "arabic", "emoji")})
src = TMP / "src.mp4"
subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=20", "-f", "lavfi", "-i", "sine=f=440:d=20",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(src)], check=True)
info = {"width": 1280, "height": 720, "duration": 20.0}
words = []; t = 1.0
for i, w in enumerate("we made a million dollars in one day and then we lost it all".split() + ["مرحبا", "بالعالم"]):
    words.append({"w": w, "s": round(t, 2), "e": round(t + 0.35, 2)}); t += 0.45 if i != 5 else 2.5      # a long pause after word 6
tr = {"language": "en", "words": words, "segments": [{"s": 1.0, "e": t, "text": " ".join(w["w"] for w in words)}]}
cases = {"vertical": {"look": {"shape": "9:16", "hook": "text", "hook_text": "This changes everything"}, "captions": {"style": "bold", "emph": True, "emoji": True}},
         "square_jump": {"look": {"shape": "1:1", "jumpcut": True}, "captions": {"style": "neon"}},
         "wide": {"look": {"shape": "16:9"}, "captions": {"style": "box"}},
         "portrait": {"look": {"shape": "4:5"}, "captions": {"style": "pop"}}}
for name, ed in cases.items():
    d = TMP / name; d.mkdir(); out = d / "clip1.mp4"; oi = {}; logs = []
    try:
        render.render_clip(src, info, tr, {"id": 1, "start": 0.5, "end": 14.0, "title": "Test clip", "edit": ed}, out, "fit", "pop", True, logs.append, None,
                           "auto", {"checked": True, "box": None}, None, None, out_info=oi)
        err = None
    except Exception as e: err = repr(e)[:300]
    w, h = fx.SHAPES[ed["look"]["shape"]]
    probe = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True).stdout.strip() if out.exists() else ""
    check(f"render {name}", err is None and probe == f"{w},{h}", err or probe)
    bad = [l for l in logs if any(k in str(l).lower() for k in ("fail", "skipped", "without", "error", "could not"))]
    check(f"no step fell back in {name}", not bad, "; ".join(map(str, bad))[:300])
    if name == "square_jump": check("jump cuts took out the pause", (oi.get("jumpcut") or {}).get("saved", 0) > 1.5, str(oi.get("jumpcut")))
    if name == "vertical": check("emoji overlay", oi.get("emoji", 0) >= 1 or not osx.font("emoji"), f"emoji font: {osx.font('emoji')}")
    check(f"subtitle file {name}", out.with_suffix(".srt").exists())
# cover through a minimal job
jid = "smoke-1"; jd = jobs.JOBS / jid; jd.mkdir(parents=True); shutil.copy(src, jd / "source.mp4")
(jd / "job.json").write_text(json.dumps({"id": jid, "video": "source.mp4", "info": info, "settings": {"mode": "auto"}, "state": "done", "log": [],
                                         "clips": [{"id": 1, "start": 1.0, "end": 12.0, "title": "Smoke test title", "edit": {"look": {"shape": "1:1"}}}]}), "utf-8")
try:
    f, t = cover.make(jid, 1, 5.0, "مرحبا بالعالم"); from PIL import Image
    check("cover picture (Arabic title)", Image.open(jd / f).size == (1080, 1080))
except Exception as e: check("cover picture (Arabic title)", False, repr(e)[:200])
check("memory reading", osx.memory()[0] > 0.5, str(osx.memory()))
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASSED" if ok else "SOME CHECKS FAILED"); sys.exit(0 if ok else 1)
