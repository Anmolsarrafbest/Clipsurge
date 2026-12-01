# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Cover pictures (thumbnails) for clips: a frame from the source video, cropped to the clip's shape around the
biggest face, with a big title. 'Auto pick' chooses a sharp frame where a face is large."""
import re, subprocess
from pathlib import Path
import cv2, numpy as np
from . import jobs, fx
from .config import FFMPEG

STYLES = ("lime", "white", "none")

def _frame(video, t):
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-i", str(video), "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=60)
    if r.returncode or not r.stdout: return None
    return cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)

def _faces(img):
    from .render import _yunet
    h, w = img.shape[:2]; s = 640 / max(w, h); small = cv2.resize(img, (int(w * s), int(h * s)))
    det = _yunet(small.shape[1], small.shape[0])
    if det is None: return []
    _, f = det.detect(small)
    return [] if f is None else [(x / s, y / s, fw / s, fh / s) for x, y, fw, fh in f[:, :4]]

def _score(img):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY); sharp = cv2.Laplacian(gray, cv2.CV_64F).var()
    faces = _faces(img); area = max((fw * fh for _, _, fw, fh in faces), default=0) / (img.shape[0] * img.shape[1])
    bright = gray.mean()
    return (min(sharp, 600) / 600) + 6 * min(area, 0.08) / 0.08 * 0.5 - (0.6 if bright < 35 or bright > 225 else 0)

def best_time(jid, cid, n=10):
    j = jobs.load(jid); c = next(x for x in j["clips"] if x["id"] == cid); video = jobs.JOBS / jid / j["video"]
    a, b = float(c["start"]), float(c["end"]); best = (-9, (a + b) / 2)
    for k in range(n):
        t = a + (b - a) * (k + 0.5) / n; img = _frame(video, t)
        if img is not None:
            s = _score(img)
            if s > best[0]: best = (s, t)
    return round(best[1], 2)

def _crop(img, ratio, game=False):
    h, w = img.shape[:2]
    if w / h > ratio: cw, ch = int(h * ratio), h
    else: cw, ch = w, int(w / ratio)
    cx, cy = w / 2, h / 2
    if not game:
        faces = _faces(img)
        if faces:
            x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3]); cx, cy = x + fw / 2, y + fh / 2 + fh * 0.6
    x0 = int(np.clip(cx - cw / 2, 0, w - cw)); y0 = int(np.clip(cy - ch / 2, 0, h - ch))
    return img[y0:y0 + ch, x0:x0 + cw]

def _font(size, arabic=False):
    from PIL import ImageFont
    for f in (() if arabic else ("C:/Windows/Fonts/ariblk.ttf",)) + ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf", "/Library/Fonts/Arial Bold.ttf", "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf", "/Library/Fonts/Arial Black.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try: return ImageFont.truetype(f, size)
        except Exception: pass
    return ImageFont.load_default()

def _arabic(text): return any("\u0590" <= ch <= "\u08ff" for ch in text)

def _wrap(draw, text, font, maxw):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= maxw or not cur: cur = t
        else: lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines

def make(jid, cid, t=None, text=None, pos="top", style="lime", upper=True):
    """Writes clips/clip<cid>_cover.jpg and returns its path relative to the job folder."""
    from PIL import Image, ImageDraw
    j = jobs.load(jid); c = next(x for x in j["clips"] if x["id"] == cid); video = jobs.JOBS / jid / j["video"]
    lk = fx.look(c.get("edit")); W, H = fx.SHAPES[lk["shape"]]
    t = float(t) if t is not None else best_time(jid, cid)
    img = _frame(video, t)
    if img is None: raise ValueError("Could not read a frame at that time")
    game = (j.get("settings") or {}).get("mode") == "gaming"
    pic = cv2.resize(_crop(img, W / H, game), (W, H), interpolation=cv2.INTER_AREA)
    im = Image.fromarray(cv2.cvtColor(pic, cv2.COLOR_BGR2RGB)).convert("RGBA")
    if text is None:                              # default: the hook, else the first short sentence of the title
        text = c.get("hook") or ""
        if not text:
            first = re.split(r"(?<=[.?!؟])\s", (c.get("title") or "").strip())[0]
            text = " ".join(first.split()[:8]) + ("\u2026" if len(first.split()) > 8 else "")
    text = re.sub(r"\s+", " ", text).strip()
    if text and style != "none":
        rtl = _arabic(text)
        if upper and not rtl: text = text.upper()
        if rtl:
            try:
                import arabic_reshaper
                from bidi.algorithm import get_display
                text = get_display(arabic_reshaper.reshape(text))
            except Exception: pass
        d = ImageDraw.Draw(im); size = int(W * 0.11)
        for _ in range(12):
            font = _font(size, rtl); lines = _wrap(d, text, font, W * 0.86)
            if len(lines) <= 3 and all(d.textlength(l, font=font) <= W * 0.9 for l in lines): break
            size = int(size * 0.88)
        lh = int(size * 1.18); block = lh * len(lines); pad = int(size * 0.35)
        y = {"top": int(H * 0.08), "middle": (H - block) // 2, "bottom": H - block - int(H * 0.12)}.get(pos, int(H * 0.08))
        ov = Image.new("RGBA", im.size, (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
        if style == "lime":                         # one block behind all lines
            bw = max(d.textlength(l, font=font) for l in lines)
            od.rounded_rectangle(((W - bw) / 2 - pad, y - pad * 0.6, (W + bw) / 2 + pad, y + block + pad * 0.3), radius=int(size * 0.18), fill=(198, 255, 0, 255))
        for k, line in enumerate(lines):
            lw = d.textlength(line, font=font); x = (W - lw) / 2; yy = y + k * lh
            if style == "lime":
                od.text((x, yy), line, font=font, fill=(0, 0, 0, 255))
            else:
                od.text((x, yy), line, font=font, fill=(255, 255, 255, 255), stroke_width=max(3, size // 12), stroke_fill=(0, 0, 0, 255))
        im = Image.alpha_composite(im, ov)
    out = jobs.JOBS / jid / "clips" / f"clip{cid}_cover.jpg"; out.parent.mkdir(exist_ok=True)
    im.convert("RGB").save(out, quality=92)
    jobs.update(jid, lambda jj: next(x for x in jj["clips"] if x["id"] == cid).update(cover={"file": f"clips/{out.name}", "t": round(t, 2), "text": text if not _arabic(text) else (c.get("hook") or c.get("title") or ""), "pos": pos, "style": style}))
    return f"clips/{out.name}", t
