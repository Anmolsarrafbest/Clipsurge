# Copyright (c) 2026 unlimitedera. All Rights Reserved.
import os, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("CLIPSURGE_DATA") or (ROOT / "data"))
JOBS = DATA / "jobs"
WEB = ROOT / "web"
JOBS.mkdir(parents=True, exist_ok=True)

LLM_URL = os.environ.get("CLIPSURGE_LLM", "http://127.0.0.1:1234/v1")
WHISPER_MODEL = os.environ.get("CLIPSURGE_WHISPER", "small")

# Homebrew's plain "ffmpeg" on macOS has no caption (libass) support; "ffmpeg-full" has it and is preferred when present.
_FULL = [Path("/opt/homebrew/opt/ffmpeg-full/bin"), Path("/usr/local/opt/ffmpeg-full/bin")]

def _find(name):
    exe = name + (".exe" if os.name == "nt" else "")
    for d in _FULL:
        if (d / exe).exists(): return str(d / exe)
    p = shutil.which(name)
    if p:
        return p
    dirs = [Path.home() / "AppData/Local/Microsoft/WinGet/Links", *sorted((ROOT / "tools").glob("ffmpeg*/bin")),
            Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")]
    for d in dirs:
        c = d / exe
        if c.exists():
            return str(c)
    return name

FFMPEG = _find("ffmpeg")
FFPROBE = _find("ffprobe")
_caps = {}

def ffmpeg_can_caption():
    """True when this ffmpeg can burn captions in (has the ass filter from libass)."""
    if "ass" not in _caps:
        try:
            import subprocess
            out = subprocess.run([FFMPEG, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
            _caps["ass"] = any(l.split()[1:2] == ["ass"] for l in out.splitlines())
        except Exception:
            _caps["ass"] = True                      # cannot tell: let the render try
    return _caps["ass"]

NO_CAPTIONS = ("Your ffmpeg cannot add captions (it was built without libass). On a Mac run: brew install ffmpeg-full "
               "and restart Clipsurge. On Linux install the ffmpeg package from your distribution.")

# Make pip-installed CUDA libraries (cublas/cudnn) visible to the GPU speech model.
def _cuda_dlls():
    import site, sys
    bases = [Path(p) for p in site.getsitepackages()] + [Path(sys.prefix) / "Lib/site-packages"]
    for b in bases:
        for d in (b / "nvidia").glob("*/bin") if (b / "nvidia").exists() else []:
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try: os.add_dll_directory(str(d))
                except Exception: pass
_cuda_dlls()
