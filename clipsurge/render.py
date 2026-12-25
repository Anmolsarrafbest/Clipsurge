# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Stages 4-7: smart crop, captions, audio polish, export."""
from .video_gpu import run_video
import os, shutil, subprocess, sys, threading
from .video_gpu import accelerated, open_capture
from pathlib import Path
import cv2
import numpy as np
from .config import FFMPEG
from .workload import encode_video, watched_ffmpeg
from . import settings, censor

W, H = 1080, 1920
_ENV = dict(os.environ, PATH=str(Path(FFMPEG).parent) + os.pathsep + os.environ.get("PATH", ""))

# ---------- face / webcam detection ----------
def _cam_from_unions(unions, min_frames=4):
    """Webcam = faces that keep showing up in the same screen region, anchored to a frame edge.
    The box is the pooled face extent plus head room and shoulders."""
    if len(unions) < min_frames:
        return None
    u = np.array(unions)
    rx1, ry1 = np.percentile(u[:, 0], 10), np.percentile(u[:, 1], 10)
    rx2, ry2 = np.percentile(u[:, 2], 90), np.percentile(u[:, 3], 90)
    pad = 0.04
    inside = np.mean((u[:, 0] >= rx1 - pad) & (u[:, 1] >= ry1 - pad) &
                     (u[:, 2] <= rx2 + pad) & (u[:, 3] <= ry2 + pad))
    rw, rh = rx2 - rx1, ry2 - ry1
    bx1, bx2 = max(0.0, rx1 - 0.04), min(1.0, rx2 + 0.05)
    by1, by2 = max(0.0, ry1 - 0.1), min(1.0, ry2 + 0.3 * rh)
    if by2 > 0.85: by2 = 1.0
    if bx1 < 0.08: bx1 = 0.0
    if bx2 > 0.92: bx2 = 1.0
    edge = bx1 <= 0.0 or bx2 >= 1.0 or by2 >= 1.0 or by1 <= 0.05
    if inside >= 0.7 and edge and rw < 0.5 and rh < 0.45:
        return (float(bx1), float(by1), float(bx2), float(by2))
    return None

def _detect_webcam_haar(video, duration, fw, fh, n=30, prog=None):
    """Sample frames across the WHOLE video once; a webcam overlay stays put, so pooling
    many frames finds it far more reliably than looking at one clip."""
    cas = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    sw = 640
    sh = int(round(fh * sw / fw / 2)) * 2
    unions = []
    for i in range(n):
        t = duration * (0.04 + 0.92 * i / max(1, n - 1))
        r = run_video([FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                            "-vf", f"scale={sw}:{sh}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                           capture_output=True, env=_ENV, timeout=60)
        if len(r.stdout) == sw * sh * 3:
            sm = np.frombuffer(r.stdout, np.uint8).reshape(sh, sw, 3)
            f = cas.detectMultiScale(cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY), 1.2, 5, minSize=(30, 30))
            if len(f):
                unions.append((min(q[0] for q in f) / sw, min(q[1] for q in f) / sh,
                               max(q[0] + q[2] for q in f) / sw, max(q[1] + q[3] for q in f) / sh))
        if prog: prog((i + 1) / n)
    return _cam_from_unions(unions, min_frames=max(5, n // 5))

def _yunet(w, h):
    from .speaker import MODEL
    if not MODEL.exists(): return None
    try: return cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), 0.6, 0.3, 20)
    except Exception: return None

def _peak(profile, lo, hi, step, floor):
    """Strongest persistent edge between index lo and hi (walking in direction step). None if nothing stands out."""
    lo, hi = max(0, lo), min(len(profile) - 1, hi)
    idx = range(lo, hi + 1) if step > 0 else range(hi, lo - 1, -1)
    best, bv = None, floor
    for i in idx:
        if profile[i] > bv: best, bv = i, profile[i]
    return best

def detect_webcam(video, duration, fw, fh, n=30, prog=None):
    """Find the streamer's webcam overlay. A face that sits in the same place in most sampled frames marks it;
    the real rectangle is then snapped to the crisp edges that stay put across all frames (game footage blurs
    away when averaged, the overlay border does not). Falls back to the older face-pooling method."""
    sw, sh = 960, int(round(fh * 960 / fw / 2)) * 2
    det = _yunet(sw, sh)
    if det is None:
        return _detect_webcam_haar(video, duration, fw, fh, n, prog)
    Ex = np.zeros((sh, sw), np.float32); Ey = Ex.copy(); faces = []; frames = 0; smalls = []
    for i in range(n):
        tt = duration * (0.04 + 0.92 * i / max(1, n - 1))
        r = run_video([FFMPEG, "-v", "error", "-ss", f"{tt:.2f}", "-i", str(video), "-frames:v", "1",
                            "-vf", f"scale={sw}:{sh}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, env=_ENV, timeout=60)
        if len(r.stdout) == sw * sh * 3:
            im = np.frombuffer(r.stdout, np.uint8).reshape(sh, sw, 3)
            g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
            smalls.append(cv2.resize(g, (192, 108), interpolation=cv2.INTER_AREA))
            Ex += np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)); Ey += np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)); frames += 1
            _, f = det.detect(im)
            faces.append([(x[0] / sw, x[1] / sh, x[2] / sw, x[3] / sh) for x in (f if f is not None else [])])
        else:
            faces.append([])
        if prog: prog((i + 1) / n)
    if frames < 5: return _detect_webcam_haar(video, duration, fw, fh, n, None)
    Ex /= frames; Ey /= frames
    allf = [(k, b) for k, fl in enumerate(faces) for b in fl]
    # faces that stay put in many frames (a webcam may show several people)
    need = max(4, int(0.25 * frames)); cands = []
    for _, b in allf:
        cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
        cnt = sum(1 for fl in faces if any(abs(o[0] + o[2] / 2 - cx) < 0.05 and abs(o[1] + o[3] / 2 - cy) < 0.07
                                           and 0.6 < o[2] / max(b[2], 1e-6) < 1.6 for o in fl))
        if cnt >= need: cands.append((cnt, cx, cy, b[2]))
    if os.environ.get("CS_DEBUG"): print("cands", cands[:4])
    if not cands:
        return _detect_webcam_haar(video, duration, fw, fh, n, None)
    cands.sort(reverse=True); reps = []
    for cnt, cx, cy, w in cands:
        if all(abs(cx - r[1]) > 0.05 or abs(cy - r[2]) > 0.07 for r in reps): reps.append((cnt, cx, cy, w))
    X = lambda v: int(v * (sw - 1)); Y = lambda v: int(v * (sh - 1))

    def refine(top0):
        # other people in the same webcam: similar size, similar persistence, nearby (not tiny chat avatars)
        group = [r for r in reps if abs(r[1] - top0[1]) < 0.3 and abs(r[2] - top0[2]) < 0.2
                 and 0.5 < r[3] / max(top0[3], 1e-6) < 2.0 and r[0] >= 0.5 * top0[0]]
        boxes = []
        for _, cx, cy, _w in group:
            near = [o for fl in faces for o in fl if abs(o[0] + o[2] / 2 - cx) < 0.05 and abs(o[1] + o[3] / 2 - cy) < 0.07]
            boxes.append((float(np.median([o[0] for o in near])), float(np.median([o[1] for o in near])),
                          float(np.median([o[0] + o[2] for o in near])), float(np.median([o[1] + o[3] for o in near]))))
        fx1 = min(b[0] for b in boxes); fy1 = min(b[1] for b in boxes); fx2 = max(b[2] for b in boxes); fy2 = max(b[3] for b in boxes)
        fwid = float(np.median([b[2] - b[0] for b in boxes])); fhei = float(np.median([b[3] - b[1] for b in boxes]))   # one person
        rows = slice(Y(fy1), max(Y(fy2), Y(fy1) + 2)); px = Ex[rows].mean(0); mx = float(np.median(px)) + 1e-3
        R = _peak(px, X(fx2), X(min(1.0, fx2 + 3.5 * fwid)), +1, 6 * mx)
        L = _peak(px, X(max(0.0, fx1 - 3.5 * fwid)), X(fx1), -1, 6 * mx)
        left = L / (sw - 1) if L is not None else (0.0 if fx1 < 0.2 else max(0.0, fx1 - 0.5 * fwid))
        right = R / (sw - 1) if R is not None else (1.0 if fx2 > 0.8 else min(1.0, fx2 + 0.5 * fwid))
        cols = slice(X(left), max(X(right), X(left) + 2)); py = Ey[:, cols].mean(1); my = float(np.median(py)) + 1e-3
        T = _peak(py, Y(max(0.0, fy1 - 3 * fhei)), Y(fy1), -1, 6 * my)
        B = _peak(py, Y(fy2), Y(min(1.0, fy2 + 3 * fhei)), +1, 6 * my)
        top = T / (sh - 1) if T is not None else (0.0 if fy1 < 0.15 else max(0.0, fy1 - 0.4 * fhei))
        bot = B / (sh - 1) if B is not None else (1.0 if fy2 > 0.8 else min(1.0, fy2 + 0.6 * fhei))
        found = sum(v is not None for v in (L, R, T, B))
        return found, top0[0], (left, top, right, bot), (L, R, T, B)

    # try each persistent face group; the real webcam is the one whose rectangle snaps to crisp overlay edges
    tried = [refine(r) for r in reps[:5]]
    tried.sort(key=lambda x: (x[0], x[1]), reverse=True)
    found, _cnt, (left, top, right, bot), (L, R, T, B) = tried[0]
    corner = (left <= 0.01 or right >= 0.99) and (top <= 0.01 or bot >= 0.99)
    if (right - left) > 0.55 or (bot - top) > 0.55 or not (found >= 2 or corner):
        return _detect_webcam_haar(video, duration, fw, fh, n, None)
    # an overlay sits on top of CHANGING content. If everything outside the box barely changes between frames
    # taken minutes apart, this is just a camera video, not a webcam on a game or screen.
    st = np.std(np.stack(smalls), axis=0); m = np.ones(st.shape, bool)
    m[int(top * 107):int(bot * 107) + 1, int(left * 191):int(right * 191) + 1] = False
    outside = float(st[m].mean()) if m.any() else 0.0
    if os.environ.get("CS_DEBUG"): print("outside variation", round(outside, 1), "edges", L, R, T, B)
    if outside < 14:
        return None
    if left < 0.03: left = 0.0          # a thin border line next to the frame edge is part of the overlay
    if right > 0.97: right = 1.0
    if top < 0.03: top = 0.0
    if bot > 0.97: bot = 1.0
    ins = 0.003      # step in from the border line itself
    return (float(min(left + (ins if left > 0 else 0), 0.9)), float(top + (ins if top > 0 else 0)),
            float(right - (ins if right < 1 else 0)), float(bot - (ins if bot < 1 else 0)))

@accelerated
def track_faces(video, start, end, fw, fh, step=0.4, prog=None):
    """Returns times, x-centers (0-1, nan = none), face_ratio, webcam box or None.
    Webcam box = (x1, y1, x2, y2) as fractions: a static face group anchored to a frame edge.
    Frames come from ffmpeg (fast even for AV1), scaled to 640 wide."""
    cas = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    sw = 640
    sh = int(round(fh * sw / fw / 2)) * 2
    ts, xs, unions = [], [], []
    command = [FFMPEG, "-v", "error", "-nostdin", "-ss", str(start), "-t", str(end - start),
               "-i", str(video), "-vf", f"fps={1 / step},scale={sw}:{sh}",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    total = max(1, int((end - start) / step))
    n = 0
    with watched_ffmpeg(command, "Face tracking", env=_ENV) as (process, advance):
        while buf := process.stdout.read(sw * sh * 3):
            if len(buf) != sw * sh * 3:
                raise RuntimeError("Incomplete face tracking frame")
            advance()
            sm = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            f = cas.detectMultiScale(cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY), 1.2, 5, minSize=(30, 30))
            if len(f):
                x, y, w, h = max(f, key=lambda r: r[2] * r[3])
                xs.append((x + w / 2) / sw)
                unions.append((min(r[0] for r in f) / sw, min(r[1] for r in f) / sh,
                               max(r[0] + r[2] for r in f) / sw, max(r[1] + r[3] for r in f) / sh))
            else:
                xs.append(np.nan)
            ts.append(n * step)
            n += 1
            if prog and n % 5 == 0:
                prog(min(1.0, n / total))
    if process.returncode:
        raise RuntimeError("FFmpeg failed during face tracking")
    xs = np.array(xs, dtype=float)
    ratio = float(np.mean(~np.isnan(xs))) if len(xs) else 0.0
    cam = _cam_from_unions(unions, min_frames=4)
    return np.array(ts), xs, ratio, cam

def smooth_path(ts, xs, fps, n_frames):
    ok = ~np.isnan(xs)
    if ok.sum() == 0:
        return np.full(n_frames, 0.5)
    path = np.interp(np.arange(n_frames) / fps, ts[ok], xs[ok])
    a, out = 0.08, np.empty(n_frames)
    out[0] = path[0]
    for i in range(1, n_frames):
        out[i] = out[i - 1] + a * (path[i] - out[i - 1])
    return out

# ---------- captions (ASS: opens in Aegisub too) ----------
def _ts(t):
    t = max(0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"

STYLES = {  # font, size, text BGR, highlight BGR, outline [, outline BGR, border style, extra tags]
    "pop":   ("Arial", 84, "FFFFFF", "3DFFC6", 6),
    "clean": ("Arial", 70, "FFFFFF", "FFFFFF", 4),
    "fire":  ("Arial", 90, "FFFFFF", "3D8AFF", 7),
    "bold":  ("Arial Black", 92, "FFFFFF", "00D7FF", 8, "000000", 1, ""),          # big, yellow active word
    "neon":  ("Arial", 86, "FFFFFF", "3DFFC6", 5, "3DFFC6", 1, "\\blur3"),         # glowing green edge
    "box":   ("Arial", 74, "FFFFFF", "3DFFC6", 14, "000000", 3, ""),               # words on a dark box
}
EMPH_BGR = "00D7FF"          # stand-out words: yellow
POS = {"bottom": (2, 420), "middle": (5, 0), "top": (8, 260)}

def _bgr(hexrgb):
    h = hexrgb.lstrip("#")
    return (h[4:6] + h[2:4] + h[0:2]).upper() if len(h) == 6 else None

def write_ass(path, words, start, end, style="pop", opts=None):
    opts = opts or {}
    W, H = opts.get("W") or globals()["W"], opts.get("H") or globals()["H"]
    from . import themes
    style, th = themes.style_for(style)              # "theme:<id>" -> the base style plus the theme's font and colors
    opts = {**th, **{k: v for k, v in opts.items() if v not in (None, "")}}   # a clip's own choice beats its theme
    st = STYLES.get(style, STYLES["pop"]); font, size, col, hi, ol = st[:5]
    olc, bstyle, xtags = (st[5], st[6], st[7]) if len(st) > 5 else ("000000", 1, "")
    if opts.get("theme_size"): size = int(opts["theme_size"])
    base = settings.get()["video"]["caption_size"]
    size = int((opts.get("size") or size * base / 84))
    hi = _bgr(opts.get("hi") or "") or hi
    col = _bgr(opts.get("text") or "") or col
    olc = _bgr(opts.get("outline") or "") or olc
    if opts.get("outline_w") is not None: ol = int(opts["outline_w"])
    if "box" in opts: bstyle = 3 if opts["box"] else (1 if bstyle == 3 else bstyle)
    font = str(opts.get("font") or font).replace(",", " ")
    emph_c = _bgr(str(opts.get("emph_color") or "")) or EMPH_BGR
    per = max(1, min(6, int(opts.get("per") or 3)))
    align, mv = POS.get(opts.get("pos") or "bottom", POS["bottom"]); mv = int(mv * H / 1920)
    upper = opts.get("upper", True)
    edits = opts.get("edits") or {}
    cens = bool(opts.get("censor"))
    tt = opts.get("title")          # {"text", "t0", "t1"}: separate on-screen title while it is narrated
    tmv, tal = (180, 8) if (opts.get("pos") or "bottom") != "top" else (760, 2); tmv = int(tmv * H / 1920)
    hk = opts.get("hook")           # {"text", "t0", "t1"}: hook headline in the first seconds
    hstyle = (f"Style: Hook,{font if th.get('font') else 'Arial Black'},{int(size * 1.0)},&H00000000,&H00000000,&H0000FFC6,&H0000FFC6,-1,0,0,0,"
              f"100,100,0,0,3,18,0,{tal},80,80,{tmv},1\n")
    tstyle = (f"Style: Title,{font},{int(size * 0.9)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,"
              f"100,100,0,0,3,16,0,{tal},90,90,{tmv},1\n")
    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\n\n"
            "[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,"
            "OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,"
            "Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
            f"Style: Default,{font},{size},&H00{col},&H00{col},&H00{olc},{'&H60000000' if bstyle == 3 else '&H80000000'},-1,0,0,0,"
            f"100,100,0,0,{bstyle},{ol},{0 if bstyle == 3 else 2},{align},60,60,{mv},1\n{tstyle}{hstyle}\n[Events]\nFormat: Layer,Start,End,Style,"
            "Name,MarginL,MarginR,MarginV,Effect,Text\n")
    ws = [dict(w, i=w.get("i", i)) for i, w in enumerate(words) if w["s"] >= start - 0.05 and w["e"] <= end + 0.3]
    ws = [w for w in ws if str(edits.get(str(w["i"]), w["w"])).strip()]   # cleaned-out words
    for i in range(1, len(ws)):               # starts must increase
        ws[i]["s"] = max(ws[i]["s"], ws[i - 1]["s"] + 0.06)
    lines = []
    starts = []                                # a new line after `per` words, or after a pause longer than 1 s
    for i in range(len(ws)):
        if i == 0 or i - starts[-1] >= per or ws[i]["s"] - ws[i - 1]["e"] > 1.0: starts.append(i)
    bounds = list(zip(starts, starts[1:] + [len(ws)]))
    emph = set()
    if opts.get("emph"):
        from . import fx
        emph = fx.emph_ids(ws, per, bounds)
    bounce = "\\fscx70\\fscy70\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)" if style == "bold" else "\\fscx92\\fscy92\\t(0,80,\\fscx100\\fscy100)"
    for g, g2 in bounds:
        grp = ws[g:g2]
        nxt = ws[g2]["s"] if g2 < len(ws) else None
        for k, w in enumerate(grp):
            s0 = w["s"] - start
            if k + 1 < len(grp):
                e = grp[k + 1]["s"] - start
            else:
                e = w["e"] + 0.2
                if nxt is not None:
                    e = min(e, nxt)
                e -= start
            e = max(e, s0 + 0.05)
            parts = []
            for m, x in enumerate(grp):
                txt = str(edits.get(str(x["i"]), x["w"])).replace("{", "").replace("}", "")
                if cens: txt = censor.mask_word(txt)
                txt = txt.upper() if upper else txt
                if g + m in emph and m != k: parts.append("{\\c&H%s&\\fscx112\\fscy112}%s{\\c&H%s&\\fscx100\\fscy100}" % (emph_c, txt, col))
                elif g + m in emph: parts.append("{\\c&H%s&\\fscx112\\fscy112}%s{\\c&H%s&\\fscx100\\fscy100}" % (hi, txt, col))
                else: parts.append(("{\\c&H%s&}%s{\\c&H%s&}" % (hi, txt, col)) if m == k else txt)
            if any("\u0590" <= ch <= "\u08ff" for p in parts for ch in p):
                # libass lays out each colour run left to right, so a right-to-left line with a highlighted word comes out
                # scrambled. Give every word its own run and put the runs in reverse order (measured on rendered frames).
                parts = [p if p.startswith("{") else "{\\c&H%s&}%s" % (col, p) for p in reversed(parts)]
            line = " ".join(parts)
            if any("\u0590" <= ch <= "\u08ff" for ch in line):   # Arabic/Hebrew: force right-to-left
                line = "\u202b" + line + "\u202c"
            anim = bounce if k == 0 else ""
            lines.append(f"Dialogue: 0,{_ts(s0)},{_ts(e)},Default,,0,0,0,,{{{anim}{xtags}}}{line}")
    if tt and tt.get("text"):
        line = str(tt["text"]).replace("{", "").replace("}", "")
        if cens: line = censor.mask_text(line)
        if any("\u0590" <= ch <= "\u08ff" for ch in line):
            line = "\u202b" + line + "\u202c"
        lines.append(f"Dialogue: 1,{_ts(tt['t0'])},{_ts(tt['t1'])},Title,,0,0,0,,{{\\fad(250,350)}}{line}")
    if hk and hk.get("text") and not (tt and tt.get("text")):
        line = str(hk["text"]).replace("{", "").replace("}", "")
        if cens: line = censor.mask_text(line)
        line = line.upper() if upper else line
        if any("\u0590" <= ch <= "\u08ff" for ch in line): line = "\u202b" + line + "\u202c"
        lines.append(f"Dialogue: 2,{_ts(hk['t0'])},{_ts(hk['t1'])},Hook,,0,0,0,,{{\\fad(120,300)\\fscx80\\fscy80\\t(0,140,\\fscx100\\fscy100)}}{line}")
    Path(path).write_text(head + "\n".join(lines) + "\n", "utf-8")
    return len(lines)

# ---------- encode ----------
DRAFT = threading.local()


def _enc():
    # The shared FFmpeg runner upgrades this software recipe when VRAM permits.
    if getattr(DRAFT, "on", False):
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]


def _normalize(raw, final):
    cfg = settings.get()
    if not cfg["features"]["loudness"]:
        shutil.copy2(raw, final)
        return True
    lufs = str(cfg["video"]["lufs"])
    """Loudness balance to -14 LUFS with ffmpeg-normalize; falls back to the raw file."""
    try:
        r = subprocess.run([sys.executable, "-m", "ffmpeg_normalize", str(raw), "-o", str(final), "-f", "-nt", "ebu",
                        "-t", lufs, "-tp", "-1.5", "-c:a", "aac", "-b:a", "160k"],
                           capture_output=True, text=True, env=_ENV)
        good = r.returncode == 0 and Path(final).exists()
    except Exception:
        good = False
    if not good:
        shutil.copy2(raw, final)
        return False
    return True

# ---------- per-clip edits: audio / video effects ----------
def _pitch(p):
    return f"aresample=48000,asetrate=48000*{p},aresample=48000,atempo={1 / p:.4f}"

VOICE = {
    "deep": _pitch(0.82), "high": _pitch(1.2), "chipmunk": _pitch(1.45), "monster": _pitch(0.7),
    "robot": "afftfilt=real='hypot(re,im)*sin(0)':imag='hypot(re,im)*cos(0)':win_size=512:overlap=0.75",
    "radio": "highpass=f=300,lowpass=f=3400,acompressor=threshold=-18dB:ratio=6,volume=1.5",
    "telephone": "highpass=f=500,lowpass=f=2800,volume=1.3",
    "megaphone": "highpass=f=400,lowpass=f=4000,acompressor=threshold=-20dB:ratio=9,volume=1.6",
    "echo": "aecho=0.8:0.88:60:0.4",
    "stadium": "aecho=0.8:0.9:1000|1800:0.3|0.25",
}

def _post(src, dst, ed, dur, log):
    """Apply the clip's audio/video edits. Returns True if a new file was written."""
    au, vi = ed.get("audio") or {}, ed.get("video") or {}
    speed = float(vi.get("speed") or 1.0)
    out_dur = dur / speed
    a = []                                   # audio chain
    if speed != 1.0: a.append(f"atempo={speed}")
    if au.get("denoise"): a.append("afftdn=nr=14:nf=-28")
    if au.get("voice") in VOICE: a.append(VOICE[au["voice"]])
    if float(au.get("bass") or 0): a.append(f"bass=g={float(au['bass'])}")
    if float(au.get("treble") or 0): a.append(f"treble=g={float(au['treble'])}")
    if au.get("leveler"): a.append("acompressor=threshold=-21dB:ratio=3:attack=20:release=250:makeup=4")
    if float(au.get("gain") or 0): a.append(f"volume={float(au['gain'])}dB")
    if au.get("mute"): a.append("volume=0")
    fi, fo = float(vi.get("fade_in") or 0), float(vi.get("fade_out") or 0)
    if fi: a.append(f"afade=t=in:st=0:d={fi}")
    if fo: a.append(f"afade=t=out:st={max(0, out_dur - fo):.2f}:d={fo}")
    v = []                                   # video chain
    if speed != 1.0: v.append(f"setpts=PTS/{speed}")
    br, ct, sa = float(vi.get("brightness") or 0), float(vi.get("contrast") or 1), float(vi.get("saturation") or 1)
    if br or ct != 1 or sa != 1: v.append(f"eq=brightness={br}:contrast={ct}:saturation={sa}")
    if fi: v.append(f"fade=t=in:st=0:d={fi}")
    if fo: v.append(f"fade=t=out:st={max(0, out_dur - fo):.2f}:d={fo}")
    music = au.get("music") if au.get("music") and Path(str(au.get("music"))).is_file() else None
    if not (a or v or music):
        return False
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
    voice = ",".join(a) if a else "anull"
    mv = float(au.get("music_vol") or 0.25)
    if music:
        duck = au.get("duck", True)
        if duck:
            fc = (f"[0:a]{voice},asplit[v1][v2];[1:a]atrim=0:{out_dur:.2f},volume={mv}[m];"
                  f"[m][v2]sidechaincompress=threshold=0.04:ratio=10:attack=20:release=500[md];"
                  f"[v1][md]amix=inputs=2:normalize=0:duration=first[a]")
        else:
            fc = (f"[0:a]{voice}[v1];[1:a]atrim=0:{out_dur:.2f},volume={mv}[m];"
                  f"[v1][m]amix=inputs=2:normalize=0:duration=first[a]")
        cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]"]
        if v: cmd += ["-vf", ",".join(v)]
    else:
        cmd += ["-map", "0:v", "-map", "0:a?"]
        if v: cmd += ["-vf", ",".join(v)]
        if a: cmd += ["-af", ",".join(a)]
    cmd += (_enc() if v else ["-c:v", "copy"]) + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)]
    encode_video(cmd, env=_ENV, stage="Video effects")
    return True

# ---------- title narration ----------
NARR_VOICES = {"en": "en-US-AndrewNeural", "ar": "ar-EG-ShakirNeural", "es": "es-ES-AlvaroNeural", "fr": "fr-FR-HenriNeural",
               "de": "de-DE-ConradNeural", "tr": "tr-TR-AhmetNeural", "ru": "ru-RU-DmitryNeural", "hi": "hi-IN-MadhurNeural",
               "ur": "ur-PK-AsadNeural", "fa": "fa-IR-FaridNeural", "he": "he-IL-AvriNeural", "pt": "pt-BR-AntonioNeural",
               "it": "it-IT-DiegoNeural", "ja": "ja-JP-KeitaNeural", "ko": "ko-KR-InJoonNeural", "zh": "zh-CN-YunxiNeural"}

def _clean_title(t):
    import re
    t = re.sub(r"#\w+", " ", t or "")
    t = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]", " ", t)      # emoji
    return re.sub(r"\s+", " ", t).strip(" -|:")

def _tts(text, voice, lang, work, cid, log):
    """Synthesize the narration. Returns (mp3 path, seconds, voice) or None."""
    import asyncio, edge_tts, re
    voice = voice if voice and voice != "auto" else NARR_VOICES.get((lang or "en")[:2], NARR_VOICES["en"])
    mp3 = work / f"clip{cid}_nar.mp3"
    try:
        for attempt in range(3):          # the free voice service sometimes returns nothing: retry
            try:
                asyncio.run(edge_tts.Communicate(text, voice).save(str(mp3)))
                break
            except edge_tts.exceptions.NoAudioReceived:
                if attempt == 2: raise
                import time; time.sleep(1.5)
        r = subprocess.run([FFMPEG, "-i", str(mp3), "-f", "null", "-"], capture_output=True, text=True, env=_ENV, timeout=30)
        m = (re.findall(r"time=(\d+):(\d+):([\d.]+)", r.stderr) or [None])[-1]
        secs = int(m[0]) * 3600 + int(m[1]) * 60 + float(m[2]) if m else 3.0
        return mp3, secs, voice
    except Exception as e:
        log(f"clip {cid}: narration skipped ({type(e).__name__}: {str(e)[:120]})")
        mp3.unlink(missing_ok=True)
        return None

def _narr_cfg(ed, job_narr, clip):
    """global < this video < this clip."""
    g = dict(settings.get().get("narration") or {})
    on, voice, vol, cap = g.get("enabled", False), g.get("voice"), g.get("volume", 1.0), g.get("title_caption", False)
    text = None
    for lay in (job_narr or {}, ed.get("narration") or {}):
        if lay.get("on") is not None: on = bool(lay["on"])
        if lay.get("voice"): voice = lay["voice"]
        if lay.get("vol"): vol = lay["vol"]
        if lay.get("title_caption") is not None: cap = bool(lay["title_caption"])
        if lay.get("text"): text = lay["text"]
    return {"on": on, "voice": voice, "vol": float(vol or 1.0), "caption": cap,
            "text": _clean_title(text or clip.get("title") or "")}

def _mix_narration(raw, mp3, secs, vol, work, cid, log, secs_total=3600.0):
    """Mix the voice over the start of the clip; the original sound ducks while it speaks."""
    mixed = work / f"clip{cid}_nar.mp4"
    try:
        fc = (f"[1:a]adelay=300|300,volume={vol},apad[n];[n]asplit[n1][n2];"
              f"[0:a][n2]sidechaincompress=threshold=0.015:ratio=14:attack=10:release=350:makeup=1[d];"
              f"[d][n1]amix=inputs=2:normalize=0:duration=first,atrim=duration={secs_total:.3f}[a]")
        encode_video([FFMPEG, "-y", "-v", "error", "-i", str(raw), "-i", str(mp3), "-filter_complex", fc,
                            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart", str(mixed)], env=_ENV, stage="Narration mix")
        mixed.replace(raw)
        return True
    except Exception as e:
        log(f"clip {cid}: narration skipped ({type(e).__name__}: {str(e)[:120]})")
        return False
    finally:
        mp3.unlink(missing_ok=True); mixed.unlink(missing_ok=True)

# ---------- render ----------
def _run_ffmpeg(cmd, cwd, dur, prog, lo=0.0, hi=0.9):
    """Run ffmpeg with live progress (0-1 mapped into lo..hi)."""
    def report(seconds):
        if prog:
            prog(lo + (hi - lo) * min(1.0, seconds / dur))

    encode_video(cmd, cwd=cwd, env=_ENV, on_time=report)


def _plan_speaker(video, start, end, fw, fh, tr, prog, log, clip):
    try:
        from . import speaker
        if prog: prog(0.03, "Finding who is speaking")
        return speaker.plan(video, start, end, fw, fh, tr["words"],
                            prog=(lambda f: prog and prog(0.03 + 0.05 * f)), log=lambda m: log(f"clip {clip['id']}: {m}"))
    except Exception as e:
        log(f"clip {clip['id']}: speaker detection failed ({type(e).__name__}: {e})")
        return None

def _game_crop_x(video, start, end, fw, fh, cw):
    """Pick a 9:16 horizontal crop X offset that keeps a third-person protagonist AND the center crosshair in frame."""
    center_x = (fw - cw) // 2
    if cw >= fw:
        return 0
    try:
        cap = open_capture(video)
        if not cap.isOpened():
            return center_x
        samples = []
        for f in (0.15, 0.35, 0.55, 0.75, 0.9):
            cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end - start) * f) * 1000.0)
            ok, fr = cap.read()
            if ok and fr is not None:
                samples.append(cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), (160, 90)))
        cap.release()
        if len(samples) < 2:
            return center_x
        stack = np.stack(samples, axis=0).astype(np.float32)
        # Lower-middle band where third-person protagonists stand; high edge contrast + low temporal variance = character
        band = stack[:, 40:84, :]
        std_t = band.std(axis=0) + 1.0
        gx = np.abs(np.diff(band.mean(axis=0), axis=1, prepend=band.mean(axis=0)[:, :1]))
        score_x = (gx / (std_t * 0.25 + 4.0)).mean(axis=0)
        # Compare left-shoulder (0.28..0.45), center (0.42..0.58), right-shoulder (0.56..0.72)
        l_sc = float(score_x[45:72].mean())
        c_sc = float(score_x[67:93].mean())
        r_sc = float(score_x[90:115].mean())
        # Keep crosshair (fw * 0.5) inside the crop while giving room for left/right shoulder character
        min_x = max(0, int(fw * 0.5 - cw * 0.86))
        max_x = min(fw - cw, int(fw * 0.5 - cw * 0.14))
        if l_sc >= c_sc * 0.98 and l_sc >= r_sc * 0.90:
            return min_x
        if r_sc > l_sc * 1.35 and r_sc > c_sc * 1.35:
            return max_x
        return center_x
    except Exception:
        return center_x


def render_clip(video, info, tr, clip, out_path, layout="auto", cap_style="pop",
                captions=True, log=print, prog=None, mode="auto", webcam=None, narr=None, censor_job=None, out_info=None):
    from . import fx, extras
    ed = clip.get("edit") or {}
    if ed.get("content_mode") in {"coop_hindi","solo_silent"}:
        from GameplayAutomation.tools import coop_render, vertical_renderer, short_titles
        editorial = ed.get("editorial") or clip.get("editorial") or {}
        if ed["content_mode"]=="coop_hindi":
            story = dict(ed["story"],source=str(video))
            if editorial and "editorial" not in story:
                story["editorial"] = editorial
            coop_render.render(story,out_path,ed.get("cold_open",False))
        else:
            hook = short_titles.public_title(video,ed.get("game","Gameplay"),clip)
            vertical_renderer.render(
                [dict(path=video,start=float(clip["start"]),end=float(clip["end"]))],
                out_path,
                vertical_renderer.SOLO,
                hook,
                sfx_events=editorial.get("sfx_events") or ed.get("sfx_events") or (),
                transition_events=editorial.get("transition_events") or ed.get("transition_events") or (),
                editorial=editorial,
                callouts=editorial.get("silent_callouts") or ed.get("silent_callouts") or (),
            )
        if out_info is not None:
            out_info["shape"]="9:16"
        if prog:
            prog(1.0,"Done")
        return ed["content_mode"]
    layout = ed.get("layout") or layout
    cp = ed.get("captions") or {}
    cap_style = cp.get("style") or cap_style
    if cap_style == "off": captions = False
    start, end = float(clip["start"]), float(clip["end"])
    start0, end0 = start, end
    out_path = Path(out_path)
    work = out_path.parent
    info_out = out_info if out_info is not None else {}
    lk = fx.look(ed); shape = lk["shape"]; W, H = fx.SHAPES[shape]; info_out["shape"] = shape
    if shape == "16:9" and layout != "manual": layout = "fit"          # a wide clip shows the whole frame
    elif shape != "9:16" and layout == "speaker": layout = "auto"
    if lk["jumpcut"]:
        plan = fx.jumpcut_plan(tr["words"], start, end, float(lk["jc_gap"] or 0.45), bool(lk["jc_fillers"]))
        if plan:
            if prog: prog(0.01, "Cutting out pauses")
            try:
                jc = fx.build_jumpcut(video, plan, start, work / f"clip{clip['id']}_jc.mp4", _enc())
                video, start, end = jc, 0.0, plan["dur"]; tr = dict(tr, words=plan["words"])
                info_out["jumpcut"] = {"saved": plan["saved"], "cuts": len(plan["segs"]) - 1, "fillers": plan["fillers"]}
                log(f"clip {clip['id']}: jump cuts took out {plan['saved']:.1f} s ({len(plan['segs']) - 1} cuts, {plan['fillers']} with filler words)")
            except Exception as e:
                log(f"clip {clip['id']}: jump cuts skipped ({type(e).__name__}: {str(e)[:120]})")
    dur = end - start
    raw = work / f"clip{clip['id']}_raw.mp4"
    ass_name = f"clip{clip['id']}.ass"
    cens = censor.enabled(ed.get("censor"), censor_job)
    nr = _narr_cfg(ed, narr, clip)
    tts = None
    if nr["on"] and nr["text"]:
        if prog: prog(0.01, "Recording title narration")
        tts = _tts(censor.narration_text(nr["text"]) if cens else nr["text"], nr["voice"], tr.get("language"), work, clip["id"], log)
    title_ev = None
    if tts and nr["caption"]:
        sp = float((ed.get("video") or {}).get("speed") or 1.0)
        title_ev = {"text": nr["text"], "t0": 0.15 / sp, "t1": (0.3 + tts[1] + 0.5) / sp}
    cap_words = tr["words"]
    want = (lk.get("cap_lang") or "").strip().lower()
    if captions and want and want[:2] != str(tr.get("language") or "")[:2]:
        if prog: prog(0.015, "Translating captions")
        ws = [w for w in tr["words"] if w["s"] >= start - 0.05 and w["e"] <= end + 0.3 and str(w["w"]).strip()]
        tw = fx.translate_words(ws, want, work / "translations", log)
        if tw: cap_words = tw; info_out["cap_lang"] = want; log(f"clip {clip['id']}: captions translated to {fx.LANGS.get(want, want)}")
    per = max(1, min(6, int(cp.get("per") or 3)))
    hook = None
    if lk["hook"] != "off" and not title_ev:
        if lk["hook"] == "text": htxt = (lk.get("hook_text") or "").strip()
        elif clip.get("hook") and clip.get("hook_src") == [round(start0, 2), round(end0, 2)]: htxt = clip["hook"]
        else:
            if prog: prog(0.018, "Writing the hook")
            said = " ".join(str(w["w"]) for w in tr["words"] if w["s"] >= start - 0.05 and w["e"] <= end + 0.3)
            htxt, by_ai = fx.make_hook(said, clip.get("title") or "", tr.get("language"))
            info_out["hook"] = htxt; info_out["hook_src"] = [round(start0, 2), round(end0, 2)]
            if not by_ai: log(f"clip {clip['id']}: hook uses the clip title (the AI model gave no usable hook)")
        if htxt: hook = {"text": htxt, "t0": 0.05, "t1": min(2.8, max(1.0, dur - 0.2))}
    broll = []
    if lk["broll"]:
        if prog: prog(0.02, "Finding B-roll")
        ws = [w for w in tr["words"] if w["s"] >= start - 0.05 and w["e"] <= end + 0.3 and str(w["w"]).strip()]
        broll = fx.broll_sources([dict(b, t=b["t"] - start) for b in fx.broll_plan(ws, log)], shape, log)
        broll = [b for b in broll if b["t"] + 0.5 < dur]
        if broll: info_out["broll"] = [{"t": b["t"], "q": b["q"], "credit": b.get("credit")} for b in broll]
    emojis = []
    if captions and lk["emoji"]:
        cw_ = [w for w in cap_words if w["s"] >= start - 0.05 and w["e"] <= end + 0.3 and str(w["w"]).strip()]
        for k, (t0, t1, ch) in enumerate(fx.emoji_plan(cw_, per)):
            png = fx.emoji_png(ch, work / f"clip{clip['id']}_emo{k}.png", int(150 * W / 1080))
            if png: emojis.append((t0 - start, t1 - start, png))
        if emojis: info_out["emoji"] = len(emojis)
    n_cap = write_ass(work / ass_name, cap_words if captions else [], start, end, cap_style,
                      {**cp, "edits": ed.get("word_edits"), "title": title_ev, "censor": cens, "W": W, "H": H,
                       "emph": lk["emph"], "hook": hook}) if (captions or title_ev or hook) else 0
    from .config import ffmpeg_can_caption, NO_CAPTIONS
    if n_cap and not ffmpeg_can_caption():          # the clip still renders; the user is told why it has no captions
        log(f"clip {clip['id']}: {NO_CAPTIONS}"); n_cap = 0
    decor = bool(broll or emojis)
    ass = f",ass=filename={ass_name}" if n_cap and not decor else ""
    fw, fh = info["width"], info["height"]
    ts = xs = cam = spk = None
    used = layout
    if prog: prog(0.02, "Finding webcam and faces")
    if layout == "speaker":
        spk = _plan_speaker(video, start, end, fw, fh, tr, prog, log, clip)
        used = "speaker" if spk and spk["segments"] else "fit"
    elif layout in ("auto", "follow", "stack"):
        known = webcam is not None and webcam.get("checked")
        cam = tuple(webcam["box"]) if known and webcam.get("box") else None
        ratio = 0.0
        need_track = layout == "follow" or (not cam and mode != "gaming" and layout in ("auto", "stack"))
        if need_track or not known:
            ts, xs, ratio, c2 = track_faces(video, start, end, fw, fh,
                                            prog=(lambda f: prog and prog(0.02 + 0.06 * f)))
            if not known:
                cam = c2
        if layout == "auto" or (layout == "stack" and not cam):
            if cam:
                used = "stack"
            elif mode == "gaming":
                used = "fit"        # gameplay is the content: never zoom on faces
            else:
                used = "follow" if ratio >= 0.4 else "fit"
                if used == "follow" and shape == "9:16":    # two or more people on screen: cut to whoever is talking
                    spk = _plan_speaker(video, start, end, fw, fh, tr, prog, log, clip)
                    if spk and spk["people"] >= 2 and spk["segments"]:
                        used = "speaker"
        log(f"clip {clip['id']}: webcam {'yes' if cam else 'no'} -> {used}")
    if prog: prog(0.08, "Encoding video")

    if used == "follow":       # one ffmpeg pass: the crop position is sent to ffmpeg as timed commands (was a Python frame loop)
        cap = open_capture(video); fps = cap.get(cv2.CAP_PROP_FPS) or 30; cap.release()
        cw = min(fw, int(fh * W / H)) // 2 * 2
        n = max(1, int(dur * fps))
        path = smooth_path(ts, xs, fps, n)
        cmdf = work / f"clip{clip['id']}_follow.cmd"
        xs_ = [int(np.clip(path[i] * fw - cw / 2, 0, fw - cw)) for i in range(n)]
        with open(cmdf, "w", encoding="ascii") as fh_:
            last = None
            for i in range(0, n, 2):
                if xs_[i] != last: fh_.write(f"{i / fps:.3f} crop x {xs_[i]};\n"); last = xs_[i]
        fc = (f"[0:v]sendcmd=f={cmdf.name},crop=w={cw}:h={fh}:x={xs_[0]}:y=0,scale={W}:{H}:flags=lanczos,"
              f"format=yuv420p{ass}[v]")
        cmd = [FFMPEG, "-y", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(video),
               "-filter_complex", fc, "-map", "[v]", "-map", "0:a?", *_enc(),
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", raw.name]
        try: _run_ffmpeg(cmd, work, dur, prog, 0.08, 0.9)
        finally: cmdf.unlink(missing_ok=True)
    else:
        fc = None
        if used == "stack":     # webcam on top, gameplay below (gameplay slice avoids the webcam)
            bx1, by1, bx2, by2 = cam
            top_h = int(700 * H / 1920)
            cropw = (bx2 - bx1) * fw
            croph = cropw * top_h / W
            if croph < (by2 - by1) * fh:
                croph = (by2 - by1) * fh
                cropw = croph * W / top_h
            croph = int(min(fh, croph))
            cropw = int(min(fw, croph * W / top_h, max(cropw, 1)))
            cropw = max(cropw, 2)
            x0 = int(np.clip((bx1 + bx2) / 2 * fw - cropw / 2, 0, fw - cropw))
            y0 = int(np.clip((by1 + by2) / 2 * fh - croph / 2, 0, fh - croph))
            bot_h = H - top_h
            gw = int(min(fw, fh * W / bot_h))
            gx = (fw - gw) // 2
            if bx2 <= 0.5:
                gx = int(np.clip(max(gx, bx2 * fw), 0, fw - gw))
            elif bx1 >= 0.5:
                gx = int(np.clip(min(gx, bx1 * fw - gw), 0, fw - gw))
            fc = (f"[0:v]split[a][b];[a]crop={cropw}:{croph}:{x0}:{y0},scale={W}:{top_h}[t];"
                  f"[b]crop={gw}:{fh}:{gx}:0,scale={W}:{bot_h}[g];[t][g]vstack,format=yuv420p{ass}[v]")
        elif used == "speaker":  # hard cuts between still crops of whoever is talking
            segs = spk["segments"]
            nseg = len(segs)
            parts, labels = [], []
            for k, sg in enumerate(segs):
                x0, y0, cw, ch = sg["crop"]
                t1 = dur if k == nseg - 1 else sg["t1"]
                parts.append(f"[s{k}]trim=start={sg['t0']:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                             f"crop={cw}:{ch}:{x0}:{y0},scale={W}:{H}:flags=lanczos,setsar=1[v{k}]")
                labels.append(f"[v{k}]")
            split = f"[0:v]split={nseg}" + "".join(f"[s{k}]" for k in range(nseg)) if nseg > 1 else None
            if nseg > 1:
                fc = split + ";" + ";".join(parts) + ";" + "".join(labels) + f"concat=n={nseg}:v=1:a=0,format=yuv420p{ass}[v]"
            else:
                x0, y0, cw, ch = segs[0]["crop"]
                fc = f"[0:v]crop={cw}:{ch}:{x0}:{y0},scale={W}:{H}:flags=lanczos,format=yuv420p{ass}[v]"
            log(f"clip {clip['id']}: speaker cuts {nseg} shots, {spk['people']} people")
        elif used == "manual":  # user-placed crop box, optional pan to a second position
            m = ed.get("manual") or {}
            ch = int(max(0.25, min(1.0, float(m.get("zoom", 1.0)))) * fh) // 2 * 2
            cw = min(fw, int(ch * W / H)) // 2 * 2
            def px(c): return int(np.clip(float(c) * fw - cw / 2, 0, fw - cw))
            x0 = px(m.get("cx", 0.5))
            x1 = px(m["cx2"]) if m.get("cx2") not in (None, "") else x0
            y0 = int(np.clip(float(m.get("cy", 0.5)) * fh - ch / 2, 0, fh - ch))
            xe = f"{x0}+({x1}-{x0})*t/{dur:.3f}" if x1 != x0 else str(x0)
            fc = f"[0:v]crop={cw}:{ch}:x='{xe}':y={y0},scale={W}:{H}:flags=lanczos,format=yuv420p{ass}[v]"
        elif used in ("game", "fill"):    # gameplay only, 9:16 crop shifted to keep protagonist + crosshair in frame
            cw = min(fw, int(fh * W / H)) // 2 * 2
            gx = _game_crop_x(video, start, end, fw, fh, cw)
            fc = f"[0:v]crop={cw}:{fh}:{gx}:0,scale={W}:{H}:flags=lanczos,format=yuv420p{ass}[v]"
        else:                   # fit: full frame over a blurred copy (blurred small, then scaled up: same look, about 8x faster)
            bw, bh = W // 4 // 2 * 2, H // 4 // 2 * 2
            fit = f"scale={W}:-2" if W / H <= info["width"] / info["height"] else f"scale=-2:{H}"
            fc = (f"[0:v]split[a][b];[a]scale={bw}:{bh}:force_original_aspect_ratio=increase,"
                  f"crop={bw}:{bh},boxblur=8:2,scale={W}:{H}:flags=bilinear[bg];[b]{fit}[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p{ass}[v]")
        cmd = [FFMPEG, "-y", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(video),
               "-filter_complex", fc, "-map", "[v]", "-map", "0:a?", *_enc(),
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", raw.name]
        _run_ffmpeg(cmd, work, dur, prog, 0.08, 0.9)
    if decor:
        if prog: prog(0.9, "Adding B-roll and emoji")
        dec = work / f"clip{clip['id']}_dec.mp4"
        pos = cp.get("pos") or "bottom"; size = int(cp.get("size") or 84); eh = int(150 * W / 1080)
        mv = int({"bottom": 420, "middle": 0, "top": 260}[pos] * H / 1920)
        ey = {"bottom": H - mv - size * 1.5 - eh, "middle": H / 2 - size - eh - 10, "top": mv + size * 1.6 + 10}[pos]
        try:
            fx.decorate(raw, dec, W, H, ass_name if n_cap else None, broll, emojis, max(10, ey), dur, work, _enc())
            raw.unlink(missing_ok=True); dec.replace(raw)
            if broll: log(f"clip {clip['id']}: B-roll " + ", ".join(f"\"{b['q']}\" at {b['t']:.1f} s ({b.get('credit')})" for b in broll))
        except Exception as e:
            log(f"clip {clip['id']}: B-roll/emoji pass failed, captions added without them ({str(e)[:120]})")
            dec.unlink(missing_ok=True)
            if n_cap:
                fb = work / f"clip{clip['id']}_cap.mp4"
                try: fx._run(["-i", raw.name, "-vf", f"ass=filename={ass_name}", "-map", "0:v", "-map", "0:a?", "-c:a", "copy"] + _enc() + [fb.name], cwd=work); raw.unlink(missing_ok=True); fb.replace(raw)
                except Exception: fb.unlink(missing_ok=True)
        for _, _, png in emojis: Path(png).unlink(missing_ok=True)
    if prog: prog(0.93, "Balancing loudness")
    if ed.get("audio") or ed.get("video"):
        if prog: prog(0.9, "Applying sound and video effects")
        fx = work / f"clip{clip['id']}_fx.mp4"
        if _post(raw, fx, ed, dur, log):
            raw.unlink(missing_ok=True); fx.replace(raw)
    if tts:
        if _mix_narration(raw, tts[0], tts[1], nr["vol"], work, clip["id"], log, dur / float((ed.get("video") or {}).get("speed") or 1.0)):
            log(f"clip {clip['id']}: narration ({tts[2]}){' + title caption' if title_ev else ''}: {nr['text'][:60]}")
    norm = (ed.get("audio") or {}).get("normalize", True)
    if norm:
        ok = _normalize(raw, out_path)
    else:
        shutil.copy2(raw, out_path); ok = True
    raw.unlink(missing_ok=True)
    for f in work.glob(f"clip{clip['id']}_jc.mp4"): f.unlink(missing_ok=True)
    try: extras.write_srt(out_path.with_suffix(".srt"), cap_words, start, end, cens)      # before branding, which shifts it
    except Exception as e: log(f"clip {clip['id']}: subtitle file skipped ({type(e).__name__})")
    if clip.get("credit"):                     # reshared video: the original creator's name stays on screen
        try:
            from . import reshare
            if reshare.burn(out_path, clip["credit"], work, log): log(f"clip {clip['id']}: credit added on screen")
        except Exception as e: log(f"clip {clip['id']}: credit text skipped ({type(e).__name__})")
    try:
        from . import brand
        if brand.active():
            if prog: prog(0.98, "Adding your branding")
            if brand.apply(out_path, work, log): log(f"clip {clip['id']}: branding added")
    except Exception as e: log(f"clip {clip['id']}: branding skipped ({type(e).__name__})")
    if prog: prog(1.0, "Done")
    if not ok:
        log(f"clip {clip['id']}: loudness step skipped")
    return used
