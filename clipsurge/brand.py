# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Branding kit (experimental): a logo or text watermark, and an intro and outro, added to every clip when it finishes rendering.
It is the last step on the finished file. If anything goes wrong the clip is left exactly as it was."""
import json, re, subprocess, shutil
from pathlib import Path
from .config import DATA, FFMPEG

DIR = DATA / "brand"; CFG = DIR / "brand.json"
W, H = 1080, 1920
DEF = {"enabled": False, "kind": "none", "text": "", "pos": "tl", "size": 18, "opacity": 90, "intro": 0.0, "outro": 0.0}
POS = {"tl": "48:96", "tr": "W-w-48:96", "bl": "48:H-h-380", "br": "W-w-48:H-h-380", "bc": "(W-w)/2:H-h-380", "c": "(W-w)/2:(H-h)/2"}

def _env():
    from .render import _ENV
    return _ENV

def cfg():
    try: c = {**DEF, **json.loads(CFG.read_text("utf-8"))}
    except Exception: c = dict(DEF)
    c["has_logo"] = (DIR / "logo.png").exists(); c["has_text"] = (DIR / "text.png").exists()
    return c

def _save(c):
    DIR.mkdir(parents=True, exist_ok=True); CFG.write_text(json.dumps({k: c[k] for k in DEF}, indent=1), "utf-8")

def update(d):
    c = cfg()
    if "enabled" in d: c["enabled"] = bool(d["enabled"])
    if d.get("kind") in ("none", "logo", "text"): c["kind"] = d["kind"]
    if d.get("pos") in POS: c["pos"] = d["pos"]
    if "size" in d: c["size"] = max(5, min(45, int(d["size"])))
    if "opacity" in d: c["opacity"] = max(10, min(100, int(d["opacity"])))
    if "text" in d:
        c["text"] = str(d["text"]).strip()[:40]
        if c["text"]: _make_text(c["text"])
    _save(c); return cfg()

def _make_text(text):
    from PIL import Image, ImageDraw, ImageFont
    DIR.mkdir(parents=True, exist_ok=True)
    for f in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(f).exists(): font = ImageFont.truetype(f, 120); break
    else: font = ImageFont.load_default()
    d = ImageDraw.Draw(Image.new("RGBA", (10, 10))); box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0] + 40, box[3] - box[1] + 40
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0)); dr = ImageDraw.Draw(img)
    dr.text((22 - box[0], 22 - box[1]), text, font=font, fill=(0, 0, 0, 150))          # soft shadow so it reads on any picture
    dr.text((18 - box[0], 18 - box[1]), text, font=font, fill=(255, 255, 255, 255))
    img.save(DIR / "text.png")

def set_logo(data):
    from PIL import Image
    import io
    DIR.mkdir(parents=True, exist_ok=True)
    try: im = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception: raise ValueError("That file is not a picture. Use a PNG, JPG or WebP.")
    im.thumbnail((900, 900)); im.save(DIR / "logo.png")
    c = cfg(); c["kind"] = "logo"; _save(c); return cfg()

def _probe(path):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True, env=_env())
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 0.0, "Audio:" in r.stderr, "Video:" in r.stderr

def set_bumper(which, src, max_s=6.0):
    """Convert an intro or outro into exactly what the clips are (1080x1920, 30 fps, stereo 48 kHz, -14 LUFS) so it can be joined."""
    if which not in ("intro", "outro"): raise ValueError("intro or outro")
    dur, has_a, has_v = _probe(src)
    if not has_v or dur <= 0: raise ValueError("That file has no video")
    DIR.mkdir(parents=True, exist_ok=True); out = DIR / f"{which}.mp4"; t = min(dur, max_s)
    vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,fps=30,setsar=1,format=yuv420p"
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src)]
    if has_a: cmd += ["-t", f"{t:.2f}", "-vf", vf, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,aformat=channel_layouts=stereo"]
    else: cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{t:.2f}", "-vf", vf, "-map", "0:v", "-map", "1:a"]
    from .render import _enc
    cmd += _enc() + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=_env())
    if r.returncode or not out.exists(): raise ValueError("Could not read that video: " + r.stderr[-120:])
    c = cfg(); c[which] = round(_probe(out)[0], 2); _save(c); return cfg()

def remove(what):
    c = cfg()
    if what == "logo": (DIR / "logo.png").unlink(missing_ok=True); c["kind"] = "none" if c["kind"] == "logo" else c["kind"]
    elif what in ("intro", "outro"): (DIR / f"{what}.mp4").unlink(missing_ok=True); c[what] = 0.0
    _save(c); return cfg()

def _mark(c):
    if c["kind"] == "logo" and (DIR / "logo.png").exists(): return DIR / "logo.png"
    if c["kind"] == "text" and (DIR / "text.png").exists(): return DIR / "text.png"
    return None

def active():
    c = cfg(); return c["enabled"] and (_mark(c) is not None or (c["intro"] and (DIR / "intro.mp4").exists()) or (c["outro"] and (DIR / "outro.mp4").exists()))

def intro_len():
    c = cfg(); return c["intro"] if c["enabled"] and (DIR / "intro.mp4").exists() else 0.0

def _overlay(c):
    return f"scale={int(W * c['size'] / 100)}:-1,format=rgba,colorchannelmixer=aa={c['opacity'] / 100:.2f}", POS[c["pos"]]

def apply(path, work, log=print):
    """Brand the finished clip in place. Any failure leaves the clip untouched."""
    c = cfg(); path = Path(path)
    if not c["enabled"]: return False
    mark = _mark(c); intro = DIR / "intro.mp4" if c["intro"] and (DIR / "intro.mp4").exists() else None; outro = DIR / "outro.mp4" if c["outro"] and (DIR / "outro.mp4").exists() else None
    if not (mark or intro or outro): return False
    _, has_a, _ = _probe(path); tmp = path.with_name(path.stem + ".brand.mp4")
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(path)]; n = 1; idx = {}
    if mark: cmd += ["-i", str(mark)]; idx["m"] = n; n += 1
    if intro: cmd += ["-i", str(intro)]; idx["i"] = n; n += 1
    if outro: cmd += ["-i", str(outro)]; idx["o"] = n; n += 1
    if not has_a: cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]; idx["s"] = n; n += 1
    fc = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,format=yuv420p[m0]"]
    if mark:
        f, xy = _overlay(c); fc.append(f"[{idx['m']}:v]{f}[wm]"); fc.append(f"[m0][wm]overlay={xy}:format=auto,format=yuv420p[mv]")
    else: fc.append("[m0]null[mv]")
    a_in = f"[{idx['s']}:a]atrim=0:{_probe(path)[0]:.2f}," if not has_a else "[0:a]"
    fc.append(f"{a_in}aresample=48000,aformat=channel_layouts=stereo[ma]")
    parts = ([f"[{idx['i']}:v][{idx['i']}:a]"] if intro else []) + ["[mv][ma]"] + ([f"[{idx['o']}:v][{idx['o']}:a]"] if outro else [])
    fc.append("".join(parts) + f"concat=n={len(parts)}:v=1:a=1[v][a]")
    from .render import _enc
    cmd += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]"] + _enc() + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=_env())
    if r.returncode or not tmp.exists() or tmp.stat().st_size < 1000:
        tmp.unlink(missing_ok=True); log("branding skipped: " + r.stderr[-160:].replace("\n", " ")); return False
    tmp.replace(path); return True

def preview(poster, out):
    """The chosen watermark on a clip's cover picture, so you can see where it lands."""
    c = cfg(); mark = _mark(c)
    if not mark: shutil.copy2(poster, out); return out
    f, xy = _overlay(c)
    fc = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[b];[1:v]{f}[wm];[b][wm]overlay={xy}:format=auto,scale=360:-2"
    r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(poster), "-i", str(mark), "-filter_complex", fc, "-frames:v", "1", "-q:v", "4", str(out)], capture_output=True, text=True, env=_env())
    if r.returncode: raise ValueError(r.stderr[-120:])
    return out
