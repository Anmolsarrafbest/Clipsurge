# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Branding kit (experimental): a logo or text watermark, and an intro and outro, added to every clip when it finishes rendering.
It is the last step on the finished file. If anything goes wrong the clip is left exactly as it was."""
import json, random, re, subprocess, shutil, uuid
from pathlib import Path
from .config import DATA, FFMPEG

DIR = DATA / "brand"; CFG = DIR / "brand.json"
W, H = 1080, 1920
DEF = {"enabled": False, "kind": "none", "text": "", "pos": "tl", "size": 18, "opacity": 90, "intro": 0.0, "outro": 0.0,
       "ad_on": False, "ad_mode": "rotate", "ad_pick": "", "ad_min": 20, "ads": [], "ad_next": 0}
AD_MAX_S, AD_LIBRARY = 15.0, 10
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
    if "ad_on" in d: c["ad_on"] = bool(d["ad_on"])
    if d.get("ad_mode") in ("rotate", "random", "one"): c["ad_mode"] = d["ad_mode"]
    if "ad_pick" in d: c["ad_pick"] = str(d["ad_pick"]) if any(a["id"] == d["ad_pick"] for a in c["ads"]) else ""
    if "ad_min" in d: c["ad_min"] = max(10, min(120, int(d["ad_min"])))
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

def _convert(src, out, max_s):
    """Make any video exactly what the clips are (1080x1920, 30 fps, stereo 48 kHz, -14 LUFS) so it can be joined. Returns (seconds, was_cut)."""
    dur, has_a, has_v = _probe(src)
    if not has_v or dur <= 0: raise ValueError("That file has no video")
    DIR.mkdir(parents=True, exist_ok=True); t = min(dur, max_s)
    vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,fps=30,setsar=1,format=yuv420p"
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src)]
    if has_a: cmd += ["-t", f"{t:.2f}", "-vf", vf, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,aformat=channel_layouts=stereo"]
    else: cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{t:.2f}", "-vf", vf, "-map", "0:v", "-map", "1:a"]
    from .render import _enc
    cmd += _enc() + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=_env())
    if r.returncode or not out.exists(): raise ValueError("Could not read that video: " + r.stderr[-120:])
    return round(_probe(out)[0], 2), dur > max_s + 0.2

def set_bumper(which, src, max_s=6.0):
    if which not in ("intro", "outro"): raise ValueError("intro or outro")
    c = cfg(); c[which] = _convert(src, DIR / f"{which}.mp4", max_s)[0]; _save(c); return cfg()

def add_ad(src, name):
    c = cfg()
    if len(c["ads"]) >= AD_LIBRARY: raise ValueError(f"You can keep {AD_LIBRARY} ads. Remove one first.")
    aid = uuid.uuid4().hex[:8]; (DIR / "ads").mkdir(parents=True, exist_ok=True)
    try: dur, cut = _convert(src, DIR / "ads" / f"{aid}.mp4", AD_MAX_S)
    except Exception: (DIR / "ads" / f"{aid}.mp4").unlink(missing_ok=True); raise
    c["ads"].append({"id": aid, "name": re.sub(r"\.[A-Za-z0-9]+$", "", name or "Ad")[:40] or "Ad", "dur": dur, "cut": cut}); c["ad_on"] = c["ad_on"] or len(c["ads"]) == 1
    _save(c); return cfg()

def remove_ad(aid):
    c = cfg(); c["ads"] = [a for a in c["ads"] if a["id"] != aid]; (DIR / "ads" / f"{aid}.mp4").unlink(missing_ok=True)
    if c["ad_pick"] == aid: c["ad_pick"] = ""
    _save(c); return cfg()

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
    c = cfg(); return c["enabled"] and (_mark(c) is not None or (c["intro"] and (DIR / "intro.mp4").exists()) or (c["outro"] and (DIR / "outro.mp4").exists()) or bool(c["ad_on"] and c["ads"]))

def pick_ad(c, clip_secs):
    """Which ad goes into this clip (None when ads are off, the library is empty or the clip is too short). Rotation moves on only when it is used."""
    if not (c["ad_on"] and c["ads"]) or clip_secs < c["ad_min"]: return None
    ads = [a for a in c["ads"] if (DIR / "ads" / (a["id"] + ".mp4")).exists()]
    if not ads: return None
    if c["ad_mode"] == "one": return next((a for a in ads if a["id"] == c["ad_pick"]), ads[0])
    if c["ad_mode"] == "random": return random.choice(ads)
    return ads[c["ad_next"] % len(ads)]

def split_point(path, dur, reach=4.0):
    """The middle of the clip, moved to the nearest pause in the speech (within `reach` seconds) so no word is cut in half."""
    mid = dur / 2
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path), "-vn", "-af", "silencedetect=noise=-35dB:d=0.25", "-f", "null", "-"], capture_output=True, text=True, env=_env())
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]; ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    best = None
    for a, b in zip(starts, ends):
        m = (a + b) / 2
        if abs(m - mid) <= reach and 3.0 < m < dur - 3.0 and (best is None or abs(m - mid) < abs(best - mid)): best = m
    return round(best if best is not None else mid, 2), best is not None

def shift_srt(srt, changes):
    """Move subtitle times to match what was added: changes = [(at_second, seconds_added)] in the ORIGINAL timeline."""
    srt = Path(srt)
    if not srt.exists() or not changes: return
    def sec(h, m, s, ms): return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
    def fmt(t):
        t = max(0.0, t); ms = int(round((t - int(t)) * 1000)); t = int(t)
        if ms == 1000: ms = 0; t += 1
        return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d},{ms:03d}"
    def move(t): return t + sum(add for at, add in changes if t >= at)
    def stop(a, b):                     # a line that runs across the point where something was added ends there instead of stretching over it
        for at, add in changes:
            if at > 0 and a < at < b: return at
        return b
    pat = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+) --> (\d+):(\d+):(\d+)[,.](\d+)")
    def sub(m):
        a, b = sec(*m.groups()[:4]), sec(*m.groups()[4:]); e = stop(a, b)
        return f"{fmt(move(a))} --> {fmt(move(a) + (e - a) if e != b else move(b))}"
    srt.write_text(pat.sub(sub, srt.read_text("utf-8")), "utf-8")

def _size(path):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True, env=_env())
    m = re.search(r"Video:.*?(\d{3,5})x(\d{3,5})", r.stderr)
    return (int(m.group(1)), int(m.group(2))) if m else None

def intro_len():
    c = cfg(); return c["intro"] if c["enabled"] and (DIR / "intro.mp4").exists() else 0.0

def _overlay(c, w=None):
    return f"scale={int((w or W) * c['size'] / 100)}:-1,format=rgba,colorchannelmixer=aa={c['opacity'] / 100:.2f}", POS[c["pos"]]

def apply(path, work, log=print):
    """Brand the finished clip in place. Any failure leaves the clip untouched."""
    c = cfg(); path = Path(path)
    if not c["enabled"]: return False
    mark = _mark(c); intro = DIR / "intro.mp4" if c["intro"] and (DIR / "intro.mp4").exists() else None; outro = DIR / "outro.mp4" if c["outro"] and (DIR / "outro.mp4").exists() else None
    clen, has_a, _ = _probe(path); ad = pick_ad(c, clen); adf = (DIR / "ads" / (ad["id"] + ".mp4")) if ad else None
    if not (mark or intro or outro or adf): return False
    tmp = path.with_name(path.stem + ".brand.mp4"); cut = split_point(path, clen)[0] if adf else 0.0
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(path)]; n = 1; idx = {}
    if mark: cmd += ["-i", str(mark)]; idx["m"] = n; n += 1
    if intro: cmd += ["-i", str(intro)]; idx["i"] = n; n += 1
    if outro: cmd += ["-i", str(outro)]; idx["o"] = n; n += 1
    if adf: cmd += ["-i", str(adf)]; idx["a"] = n; n += 1
    if not has_a: cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]; idx["s"] = n; n += 1
    cw, ch = _size(path) or (W, H)                       # the clip's own shape (9:16, 1:1, 4:5 or 16:9)
    fit = lambda i, lab: f"[{i}:v]scale={cw}:{ch}:force_original_aspect_ratio=decrease,pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,format=yuv420p[{lab}]"
    fc = [f"[0:v]scale={cw}:{ch}:force_original_aspect_ratio=decrease,pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,format=yuv420p[m0]"]
    for k, lab in (("i", "iv"), ("o", "ov"), ("a", "av")):
        if k in idx: fc.append(fit(idx[k], lab))
    if mark:
        f, xy = _overlay(c, cw); fc.append(f"[{idx['m']}:v]{f}[wm]"); fc.append(f"[m0][wm]overlay={xy}:format=auto,format=yuv420p[mv]")
    else: fc.append("[m0]null[mv]")
    a_in = f"[{idx['s']}:a]atrim=0:{_probe(path)[0]:.2f}," if not has_a else "[0:a]"
    fc.append(f"{a_in}aresample=48000,aformat=channel_layouts=stereo[ma]")
    if adf:                                              # the ad goes in at the middle: first half, ad, second half
        fc.append(f"[mv]split=2[mva][mvb];[ma]asplit=2[maa][mab];[mva]trim=0:{cut:.3f},setpts=PTS-STARTPTS[v1];[maa]atrim=0:{cut:.3f},asetpts=PTS-STARTPTS[a1];"
                  f"[mvb]trim=start={cut:.3f},setpts=PTS-STARTPTS[v2];[mab]atrim=start={cut:.3f},asetpts=PTS-STARTPTS[a2]")
        mid = f"[v1][a1][av][{idx['a']}:a][v2][a2]"
    else: mid = "[mv][ma]"
    parts = ([f"[iv][{idx['i']}:a]"] if intro else []) + [mid] + ([f"[ov][{idx['o']}:a]"] if outro else [])
    nseg = len(parts) + (2 if adf else 0)
    fc.append("".join(parts) + f"concat=n={nseg}:v=1:a=1[v][a]")
    from .render import _enc
    cmd += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]"] + _enc() + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=_env())
    if r.returncode or not tmp.exists() or tmp.stat().st_size < 1000:
        tmp.unlink(missing_ok=True); log("branding skipped: " + r.stderr[-160:].replace("\n", " ")); return False
    tmp.replace(path)
    try:                                                    # keep the separate subtitle file in step with what was added
        ch = ([(0.0, c["intro"])] if intro else []) + ([(cut, ad["dur"])] if adf else [])
        shift_srt(path.with_suffix(".srt"), ch)
    except Exception: pass
    if adf:
        c2 = cfg(); c2["ad_next"] = c["ad_next"] + 1; _save(c2); log(f"ad \"{ad['name']}\" added at {cut:.1f} s")
    return True

def preview(poster, out):
    """The chosen watermark on a clip's cover picture, so you can see where it lands."""
    c = cfg(); mark = _mark(c)
    if not mark: shutil.copy2(poster, out); return out
    f, xy = _overlay(c)
    fc = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[b];[1:v]{f}[wm];[b][wm]overlay={xy}:format=auto,scale=360:-2"
    r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(poster), "-i", str(mark), "-filter_complex", fc, "-frames:v", "1", "-q:v", "4", str(out)], capture_output=True, text=True, env=_env())
    if r.returncode: raise ValueError(r.stderr[-120:])
    return out
