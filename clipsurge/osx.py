# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Small helpers so Clipsurge runs on Windows, macOS and Linux: hidden/detached processes, opening folders,
memory size, fonts, folder links and the venv's python."""
import os, subprocess, sys
from pathlib import Path

WIN = os.name == "nt"
MAC = sys.platform == "darwin"

def bg(detach=False):
    """Keyword arguments for subprocess: no console window on Windows; with detach, a separate process group."""
    if WIN: return {"creationflags": 0x08000000 | (0x00000200 if detach else 0)}     # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    return {"start_new_session": True} if detach else {}

def reveal(path, select=False):
    """Open a folder in the file manager; with select, open the folder that holds the file and highlight it where possible."""
    p = Path(path)
    if WIN:
        if select and p.is_file(): subprocess.Popen(["explorer", "/select,", str(p)])
        else: subprocess.Popen(["explorer", str(p)])
    elif MAC:
        subprocess.Popen(["open", "-R", str(p)] if select and p.is_file() else ["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent if select and p.is_file() else p)], **bg(True))

def open_file(path):
    if WIN: os.startfile(str(path))           # noqa: the Windows default app
    else: subprocess.Popen(["open" if MAC else "xdg-open", str(path)], **bg(True))

def memory():
    """(total GB, free GB) of RAM."""
    try:
        if WIN:
            import ctypes
            class M(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ex", ctypes.c_ulonglong)]
            m = M(); m.l = ctypes.sizeof(M); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 2 ** 30, m.avail / 2 ** 30
        if MAC:
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip())
            vm = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
            import re
            page = int((re.search(r"page size of (\d+)", vm) or [0, 4096])[1])
            free = sum(int(x) for x in re.findall(r"Pages (?:free|inactive|speculative):\s+(\d+)", vm)) * page
            return total / 2 ** 30, free / 2 ** 30
        info = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.split()[1:2] and l.split()[1].isdigit()}
        return info.get("MemTotal", 0) / 2 ** 20, info.get("MemAvailable", info.get("MemFree", 0)) / 2 ** 20
    except Exception:
        return 0.0, 0.0

FONT_DIRS = ([Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"] if WIN else
             [Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"] if MAC else
             [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts", Path.home() / ".local/share/fonts"])
_FONT_SETS = {   # first one found wins
    "black": ["ariblk.ttf", "Arial Black.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "NotoSans-Black.ttf", "NotoSans-Bold.ttf"],
    "bold": ["arialbd.ttf", "Arial Bold.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf", "Helvetica.ttc"],
    "regular": ["arial.ttf", "Arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "NotoSans-Regular.ttf", "Helvetica.ttc"],
    "arabic": ["arialbd.ttf", "Arial Bold.ttf", "GeezaPro.ttc", "NotoSansArabic-Bold.ttf", "NotoNaskhArabic-Bold.ttf", "DejaVuSans-Bold.ttf"],
    "emoji": ["seguiemj.ttf", "Apple Color Emoji.ttc", "NotoColorEmoji.ttf"],
}
_found = {}

def font(kind="bold"):
    """Path of a font file of that kind on this computer, or None."""
    if kind in _found: return _found[kind]
    names = _FONT_SETS.get(kind, _FONT_SETS["bold"]); hit = None
    for n in names:
        for d in FONT_DIRS:
            if (d / n).exists(): hit = d / n; break
            if d.exists() and not WIN:
                try: hit = next(d.rglob(n), None)
                except Exception: hit = None
            if hit: break
        if hit: break
    _found[kind] = str(hit) if hit else None
    return _found[kind]

def link_dir(link, target):
    """A folder link (junction on Windows, symlink elsewhere). Removing it never touches the target."""
    link, target = Path(link), Path(target)
    if WIN:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, **bg())
    else:
        os.symlink(str(target), str(link), target_is_directory=True)

def venv_python(root):
    root = Path(root)
    return root / (".venv/Scripts/python.exe" if WIN else ".venv/bin/python")

def exe(name):
    return name + ".exe" if WIN else name
