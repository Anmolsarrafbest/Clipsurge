# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Clip themes: a saved caption look (font, colors, outline, box) to reuse across the videos of a project.

A theme is picked wherever a caption style is picked today; it is stored as "theme:<id>". The six built-in styles stay
as they are, so clips that use them render exactly as before. Custom themes live in data/clip_themes.json."""
import json, re, threading, time, uuid
from .config import DATA

FILE = DATA / "clip_themes.json"
_lock = threading.Lock()
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
BASES = ("pop", "bold", "neon", "box", "clean", "fire")      # the movement each theme borrows (bounce, glow, box)
FIELDS = {"font": str, "text": str, "hi": str, "outline": str, "outline_w": int, "box": bool, "emph_color": str, "size": int, "base": str}

def _rgb(bgr):
    return "#" + bgr[4:6] + bgr[2:4] + bgr[0:2]

def builtins():
    from .render import STYLES, EMPH_BGR
    names = {"pop": "Pop", "bold": "Bold", "neon": "Neon glow", "box": "Words on a box", "clean": "Clean", "fire": "Fire"}
    out = []
    for k in BASES:
        st = STYLES[k]; font, size, col, hi, ol = st[:5]; olc, bstyle = (st[5], st[6]) if len(st) > 5 else ("000000", 1)
        out.append({"id": k, "name": names[k], "builtin": True, "base": k, "font": font, "size": size, "text": _rgb(col), "hi": _rgb(hi),
                    "outline": _rgb(olc), "outline_w": ol, "box": bstyle == 3, "emph_color": _rgb(EMPH_BGR)})
    return out

def _read():
    try: return json.loads(FILE.read_text("utf-8")) if FILE.exists() else []
    except Exception: return []

def _write(items):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp"); tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False), "utf-8"); tmp.replace(FILE)

def all_themes():
    return builtins() + [dict(t, builtin=False) for t in _read()]

def get(tid):
    tid = (tid or "").split(":", 1)[-1]
    return next((t for t in all_themes() if t["id"] == tid), None)

def clean(d):
    """Validate one theme sent by the app. Unknown keys are dropped; colors must be #RRGGBB."""
    out = {"name": str(d.get("name") or "My theme").strip()[:40] or "My theme"}
    for k, typ in FIELDS.items():
        if k not in d or d[k] in (None, ""): continue
        v = d[k]
        if typ is str and k in ("text", "hi", "outline", "emph_color"):
            if not HEX.match(str(v)): raise ValueError(f"{k} must be a color like #FFCC00")
            v = str(v).upper()
        elif typ is str: v = str(v).strip()[:60]
        elif typ is int: v = int(v)
        elif typ is bool: v = bool(v)
        out[k] = v
    out["base"] = out.get("base") if out.get("base") in BASES else "pop"
    if "size" in out: out["size"] = max(30, min(160, out["size"]))
    if "outline_w" in out: out["outline_w"] = max(0, min(30, out["outline_w"]))
    if "font" in out and not re.match(r"^[\w .\-']+$", out["font"]): raise ValueError("That font name has characters a caption font cannot use")
    return out

def save(d, tid=None):
    t = clean(d)
    with _lock:
        items = _read()
        if tid:
            cur = next((x for x in items if x["id"] == tid), None)
            if not cur: raise KeyError(tid)
            cur.update(t); cur["t"] = int(time.time())
        else:
            base = get(t["base"]) or {}
            t = {**{k: base.get(k) for k in FIELDS if base.get(k) is not None}, **t}
            t["id"] = "t" + uuid.uuid4().hex[:8]; t["t"] = int(time.time()); items.append(t); cur = t
        _write(items)
    return dict(cur, builtin=False)

def delete(tid):
    with _lock:
        items = _read(); n = len(items); items = [x for x in items if x["id"] != tid]
        if len(items) == n: raise KeyError(tid)
        _write(items)

def style_for(style):
    """(base style name, overrides for write_ass) for a caption style value: a built-in name or "theme:<id>"."""
    if not str(style or "").startswith("theme:"): return style, {}
    t = get(style)
    if not t: return "pop", {}
    if t.get("builtin"): return t["id"], {}
    ov = {k: t[k] for k in ("font", "text", "hi", "outline", "outline_w", "box", "emph_color") if t.get(k) not in (None, "")}
    if t.get("size"): ov["theme_size"] = t["size"]
    return t.get("base") or "pop", ov

def fonts():
    """Font families installed on this computer (captions can only use installed fonts)."""
    try:
        from matplotlib import font_manager
        names = sorted({f.name for f in font_manager.fontManager.ttflist if f.name and not f.name.startswith(".")}, key=str.lower)
        return names[:600]
    except Exception:
        return ["Arial", "Arial Black", "Impact", "Segoe UI", "Verdana", "Tahoma", "Georgia", "Trebuchet MS", "Comic Sans MS"]
