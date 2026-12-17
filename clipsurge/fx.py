# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Clip extras: output shape, jump cuts (pauses and filler words out), keyword emphasis, emoji,
hook text, translated captions, B-roll. Every step fails safe: if it cannot run, the clip renders
the normal way and the log says why."""
from .video_gpu import run_video
import hashlib, json, re, subprocess, urllib.parse, urllib.request
from pathlib import Path
from . import settings
from .config import FFMPEG, FFPROBE, DATA

SHAPES = {"9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350), "16:9": (1920, 1080)}
DEF = {"shape": "9:16", "jumpcut": False, "jc_gap": 0.45, "jc_fillers": True, "hook": "off", "hook_text": "",
       "emph": False, "emoji": False, "cap_lang": "", "broll": False}
LANGS = {"en": "English", "ar": "Arabic", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese", "it": "Italian",
         "tr": "Turkish", "ru": "Russian", "hi": "Hindi", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "id": "Indonesian",
         "nl": "Dutch", "pl": "Polish", "ur": "Urdu", "fa": "Persian", "he": "Hebrew"}
RTL = ("ar", "he", "fa", "ur")

def look(ed):
    """Resolved extras for one clip: the clip's own choices over the global defaults in Settings."""
    g = {**DEF, **{k: v for k, v in (settings.get().get("look") or {}).items() if k in DEF}}
    own = (ed or {}).get("look") or {}
    out = {**g, **{k: v for k, v in own.items() if k in DEF and v is not None}}
    cp = (ed or {}).get("captions") or {}
    for k in ("emph", "emoji", "cap_lang"):
        if cp.get(k) is not None: out[k] = cp[k]
    if out["shape"] not in SHAPES: out["shape"] = "9:16"
    return out

def _run(cmd, cwd=None, timeout=900):
    r = run_video([FFMPEG, "-y", "-v", "error"] + cmd, capture_output=True, text=True, cwd=cwd, timeout=timeout)
    if r.returncode: raise RuntimeError(r.stderr.strip()[-300:] or "ffmpeg failed")

def _has_audio(path):
    p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a",
                        "-show_entries", "stream=index", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(p.stdout.strip())

# ---------------------------------------------------------------- jump cuts
FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "err", "ah", "ahh", "hmm", "hm", "mm", "mmm", "mhm", "eh",
           "اه", "آه", "امم", "ام", "ممم", "اممم", "إمم"}

def _norm(w): return re.sub(r"[^\w\u0600-\u06ff-]", "", str(w or "").lower())

def jumpcut_plan(words, start, end, gap=0.45, fillers=True, pad=0.12):
    """Parts of [start, end] to keep: long pauses shortened to about 2 x pad, filler words cut out.
    Returns {"segs": [(a, b)], "words": remapped words (with their original index "i"), "dur", "saved", "fillers"} or None."""
    ws = [dict(w, i=w.get("i", i)) for i, w in enumerate(words) if w["s"] >= start - 0.05 and w["e"] <= end + 0.3]
    filler = lambda w: fillers and _norm(w["w"]) in FILLERS
    speech = [w for w in ws if str(w["w"]).strip() and not filler(w)]
    if len(speech) < 2: return None
    segs = []; a = max(start, speech[0]["s"] - pad); nfill = 0
    for prev, w in zip(speech, speech[1:]):
        span_a, span_b = prev["e"], w["s"]
        had_filler = any(filler(x) and x["s"] >= span_a - 0.02 and x["e"] <= span_b + 0.02 for x in ws)
        if (span_b - span_a) > gap or (had_filler and span_b - span_a > 0.15):
            p = min(pad, max(0.03, (span_b - span_a) / 3))
            cut_a, cut_b = span_a + p, span_b - p
            if cut_b - cut_a >= 0.15:
                segs.append((a, cut_a)); a = cut_b; nfill += had_filler
    segs.append((a, min(end, speech[-1]["e"] + 0.35)))
    segs = [(x, y) for x, y in segs if y - x >= 0.12]
    if not segs: return None
    total = sum(y - x for x, y in segs); saved = (end - start) - total
    if saved < 0.3: return None
    out = []; off = 0.0
    for x, y in segs:
        for w in speech:
            if x - 0.001 <= w["s"] < y:
                out.append(dict(w, s=round(off + w["s"] - x, 3), e=round(off + min(w["e"], y) - x, 3)))
        off += y - x
    return {"segs": segs, "words": out, "dur": round(total, 3), "saved": round(saved, 2), "fillers": nfill}

def build_jumpcut(video, plan, start, out, enc):
    """Writes the tightened clip (source resolution) to `out`. Short audio fades hide the cuts."""
    has_a = _has_audio(video); fc = []; lab = ""
    for k, (a, b) in enumerate(plan["segs"]):
        a0, b0, L = a - start, b - start, b - a
        fc.append(f"[0:v]trim=start={a0:.3f}:end={b0:.3f},setpts=PTS-STARTPTS[v{k}]")
        if has_a:
            fc.append(f"[0:a]atrim=start={a0:.3f}:end={b0:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.012,afade=t=out:st={max(0, L - 0.015):.3f}:d=0.015[a{k}]")
            lab += f"[v{k}][a{k}]"
        else: lab += f"[v{k}]"
    n = len(plan["segs"])
    fc.append(lab + f"concat=n={n}:v=1:a={1 if has_a else 0}" + ("[v][a]" if has_a else "[v]"))
    span = plan["segs"][-1][1] - start + 0.2
    cmd = ["-ss", f"{start:.3f}", "-t", f"{span:.3f}", "-i", str(video), "-filter_complex", ";".join(fc), "-map", "[v]"]
    cmd += (["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if has_a else []) + enc + ["-movflags", "+faststart", str(out)]
    _run(cmd)
    return out

# ---------------------------------------------------------------- emphasis and emoji
STOP = set("""a an the and or but so if then than that this these those there here what which who whom whose when where why how
i me my mine we us our you your yours he him his she her it its they them their is am are was were be been being do does did
doing have has had having will would shall should can could may might must not no yes to of in on at by for with about from
into over under up down out off again just very really also too only own same some any all each both few more most other such
like get got go going gonna wanna know think mean thing things stuff yeah okay ok oh well right now one two lot much many
because while been even still ever every dont didnt cant wont isnt arent wasnt im youre hes shes its were theyre ive id ill
let lets say said see make made want take come came back way""".split())
POWER = set("""never always insane crazy million billion free secret best worst dead kill killed die money win won lose lost love
hate actually literally impossible shocking huge massive biggest first last only every nobody everyone everything nothing
broke rich famous banned illegal wrong truth lie lied fake real crazy wild perfect legendary""".split())

def _kscore(w):
    t = _norm(w)
    if not t or t in STOP: return 0
    s = min(len(t), 9)
    if re.search(r"\d|[$%€£]", str(w)): s += 7
    if t in POWER: s += 6
    return s

def emph_ids(words, per, bounds=None):
    """One stand-out word per caption line at most (index into `words`)."""
    keep = set()
    for g, g2 in (bounds or [(g, min(len(words), g + per)) for g in range(0, len(words), per)]):
        grp = words[g:g2]
        best = max(range(len(grp)), key=lambda k: _kscore(grp[k]["w"]), default=None)
        if best is not None and _kscore(grp[best]["w"]) >= 7: keep.add(g + best)
    return keep

EMOJI = [(r"^(fire|burn|hot|lit)", "\U0001F525"), (r"^(laugh|lol|lmao|funny|joke|hilarious)", "\U0001F602"),
         (r"^(money|cash|dollar|paid|rich|million|billion|\$)", "\U0001F4B0"), (r"^(dead|die|died|kill|death|skull)", "\U0001F480"),
         (r"^(win|won|winner|champion|trophy|victory)", "\U0001F3C6"), (r"^(love|heart|loved)", "\u2764\uFE0F"),
         (r"^(crazy|insane|mind|wild|unbelievable)", "\U0001F92F"), (r"^(wow|omg|shock|shocked|surprise)", "\U0001F62E"),
         (r"^(game|gaming|gamer|play|controller)", "\U0001F3AE"), (r"^(car|drive|driving|race|racing)", "\U0001F697"),
         (r"^(cry|crying|sad|tears)", "\U0001F622"), (r"^(angry|mad|rage|furious)", "\U0001F621"), (r"^(cool|chill)", "\U0001F60E"),
         (r"^(idea|think|smart|genius|brain)", "\U0001F9E0"), (r"^(time|clock|late|hour|minute)", "\u23F0"),
         (r"^(phone|call|text)", "\U0001F4F1"), (r"^(food|eat|eating|hungry|pizza|burger)", "\U0001F354"),
         (r"^(music|song|sing|rap)", "\U0001F3B5"), (r"^(world|earth|global|country)", "\U0001F30D"),
         (r"^(rocket|launch|space|moon)", "\U0001F680"), (r"^(strong|gym|muscle|power)", "\U0001F4AA"),
         (r"^(question|why|how)$", "\U0001F914"), (r"^(goal|target|aim)", "\U0001F3AF"), (r"^(police|cop|arrest|jail|prison)", "\U0001F6A8"),
         (r"^(scared|scary|fear|horror)", "\U0001F631"), (r"^(sleep|tired)", "\U0001F634"), (r"^(baby|kid|child)", "\U0001F476"),
         (r"^(dog|puppy)", "\U0001F436"), (r"^(cat|kitten)", "\U0001F431"), (r"^(book|read|study|school)", "\U0001F4DA"),
         (r"^(war|fight|fighting|battle|gun)", "\u2694\uFE0F"), (r"^(lie|lied|liar|fake)", "\U0001F925"), (r"^(no|never|stop)$", "\U0001F6AB")]

def emoji_plan(words, per, max_n=6, min_gap=2.5):
    """[(t0, t1, emoji)] for caption lines that contain a matching keyword."""
    out = []; last = -99.0
    for g in range(0, len(words), per):
        grp = words[g:g + per]
        if not grp or grp[0]["s"] - last < min_gap: continue
        hit = None
        for w in grp:
            t = _norm(w["w"])
            for rx, e in EMOJI:          # whole word, with ordinary endings only ("made" must not match "mad")
                if re.fullmatch("(?:" + rx.strip("^$") + r")(?:s|es|ed|d|ing|er|ers|y|ly)?", t): hit = e; break
            if hit: break
        if hit:
            t0 = grp[0]["s"]; t1 = max(t0 + 0.9, min(grp[-1]["e"] + 0.2, t0 + 2.2))
            out.append((t0, t1, hit)); last = t0
            if len(out) >= max_n: break
    return out

def emoji_png(ch, path, size=150):
    from PIL import Image, ImageDraw, ImageFont
    from . import osx
    font = None
    f = osx.font("emoji")
    for size in ((109,) if f and "Noto" in f else (120, 160, 96, 64, 48, 40, 32, 20)):     # bitmap emoji fonts only load at their own sizes
        try: font = ImageFont.truetype(f, size); break
        except Exception: font = None
    if font is None: return None
    im = Image.new("RGBA", (220, 220), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.text((10, 10), ch, font=font, embedded_color=True)
    bb = im.getbbox()
    if not bb: return None
    im = im.crop(bb); im = im.resize((size, int(im.height * size / im.width)), Image.LANCZOS); im.save(path)
    return path

# ---------------------------------------------------------------- hook text
def make_hook(text, title, lang=None):
    """3 to 7 word hook for the first seconds. AI when connected, else the clip title."""
    from . import llm
    lang_name = LANGS.get((lang or "")[:2], "") or "the same language as the text"
    r = llm.chat_json("You write the on-screen hook for the first 2 seconds of a short video, shown before anything happens. "
                      "It teases what the viewer is about to see so they stay: a question, a bold claim or a promise. "
                      "Do NOT copy a sentence from the transcript. "
                      f"3 to 7 words, in {lang_name}, no hashtags, no emoji, no quotes, true to what is said. "
                      'Examples of the style: "He did not see this coming", "Why nobody talks about this", "The worst launch ever?". '
                      'Reply with JSON only: {"hook": "..."}', f"Clip title: {title}\nWhat is said: {(text or '')[:1500]}", 120)
    h = (r or {}).get("hook") if isinstance(r, dict) else None
    h = re.sub(r"[#\"\u201c\u201d]", "", str(h or "")).strip()
    copied = _norm(h) and _norm(h) in _norm(text)                     # a quote from the clip is not a hook
    if 2 <= len(h.split()) <= 10 and not copied: return h[:70], True
    t = re.sub(r"\s+", " ", title or "").strip()
    first = re.split(r"(?<=[.?!\u061f])\s", t)[0]
    if 2 <= len(first.split()) <= 8: t = first
    return (" ".join(t.split()[:7]) if t else ""), False

# ---------------------------------------------------------------- translated captions
def _sentences(ws, max_words=14, gap=0.6):
    out, cur = [], []
    for k, w in enumerate(ws):
        if cur and (w["s"] - cur[-1]["e"] > gap or len(cur) >= max_words): out.append(cur); cur = []
        cur.append(w)
        if re.search(r"[.?!\u061f]$", str(w["w"]).strip()): out.append(cur); cur = []
    if cur: out.append(cur)
    return out

def translate_words(ws, lang, cache_dir, log=print):
    """Caption words in another language. Each sentence is translated as a whole, and its words are spread over the
    time the sentence was spoken, in proportion to their length. Returns new word list, or None (no AI / failed)."""
    from . import llm
    if not ws: return None
    sents = _sentences(ws); src = [" ".join(str(w["w"]).strip() for w in s) for s in sents]
    key = hashlib.sha1((lang + "\n" + "\n".join(src)).encode("utf-8")).hexdigest()[:16]
    cf = Path(cache_dir) / f"tr_{lang}_{key}.json"; lines = None
    if cf.exists():
        try: lines = json.loads(cf.read_text("utf-8"))
        except Exception: lines = None
    if lines is None:
        name = LANGS.get(lang, lang)
        r = llm.chat_json(f"Translate each numbered line of a spoken video transcript into {name}. Keep it natural and short, like subtitles. "
                          "Keep names. One output line per input line, same order and count. "
                          'Reply with JSON only: {"lines": ["...", "..."]}', "\n".join(f"{i + 1}. {t}" for i, t in enumerate(src)), 3000)
        lines = (r or {}).get("lines") if isinstance(r, dict) else None
        if not isinstance(lines, list) or len(lines) != len(src):
            log(f"translation to {name} skipped: " + ("no AI model connected" if r is None else "the AI model gave an unusable answer")); return None
        lines = [re.sub(r"^\s*\d+[.)]\s*", "", str(x)).strip() for x in lines]
        try: cf.parent.mkdir(parents=True, exist_ok=True); cf.write_text(json.dumps(lines, ensure_ascii=False), "utf-8")
        except Exception: pass
    out = []; idx = 10_000_000
    for s, line in zip(sents, lines):
        toks = line.split()
        if not toks: continue
        # spread the words over the time someone is actually speaking (pauses inside the sentence stay empty)
        spans = [(w["s"], max(w["e"], w["s"] + 0.05)) for w in s]; talk = sum(b - a for a, b in spans)
        tot = sum(len(x) + 1 for x in toks); acc = 0.0
        def at(f):                                   # position f (0..talk) on the real timeline
            for a, b in spans:
                if f <= b - a: return a + f
                f -= b - a
            return spans[-1][1]
        for tok in toks:
            d = talk * (len(tok) + 1) / tot
            out.append({"w": tok, "s": round(at(acc), 3), "e": round(at(acc + d - 1e-6), 3), "i": idx}); acc += d; idx += 1
    return out

# ---------------------------------------------------------------- B-roll
BROLL_CACHE = DATA / "broll_cache"
VEXT = (".mp4", ".mov", ".webm", ".mkv", ".m4v")

def broll_plan(ws, log=print, max_n=3):
    """Moments where a stock video would show a concrete thing that is said: [{"t", "d", "q"}]. Needs the AI model."""
    from . import llm
    sents = _sentences(ws, 18, 0.8)
    if len(sents) < 2: return []
    txt = "\n".join(f"{i + 1}. [{s[0]['s']:.1f}s] " + " ".join(str(w['w']) for w in s) for i, s in enumerate(sents))
    r = llm.chat_json("You pick B-roll for a short video. Choose up to 3 numbered lines that mention a concrete, filmable thing "
                      "(a place, object, animal, activity). Skip the first line. For each give a 1 to 3 word English stock video search. "
                      'Reply with JSON only: {"items": [{"line": 3, "query": "city traffic"}]}', txt, 400)
    items = (r or {}).get("items") if isinstance(r, dict) else None
    if not isinstance(items, list):
        log("B-roll skipped: " + ("no AI model connected" if r is None else "the AI model gave an unusable answer")); return []
    out, used = [], set()
    for it in items[:max_n]:
        try: n = int(it.get("line")) - 1; q = re.sub(r"[^\w\s-]", "", str(it.get("query") or "")).strip()[:40]
        except Exception: continue
        if n < 1 or n >= len(sents) or n in used or not q: continue
        s = sents[n]; t = s[0]["s"]; d = max(1.6, min(3.0, s[-1]["e"] - t))
        if any(abs(t - o["t"]) < 3.5 for o in out): continue
        used.add(n); out.append({"t": round(t, 2), "d": round(d, 2), "q": q})
    return out

def _from_folder(q, folder):
    if not folder or not Path(folder).is_dir(): return None
    words = [w for w in re.findall(r"\w+", q.lower()) if len(w) > 2]
    best, score = None, 0
    for f in Path(folder).rglob("*"):
        if f.suffix.lower() not in VEXT: continue
        name = f.stem.lower(); s = sum(w in name for w in words)
        if s > score: best, score = f, s
    return best

def _from_pexels(q, key, shape, log=print):
    if not key: return None
    orient = {"9:16": "portrait", "4:5": "portrait", "1:1": "square", "16:9": "landscape"}.get(shape, "portrait")
    BROLL_CACHE.mkdir(parents=True, exist_ok=True)
    try:
        req = urllib.request.Request("https://api.pexels.com/videos/search?" + urllib.parse.urlencode({"query": q, "orientation": orient, "per_page": 5, "size": "medium"}),
                                     headers={"Authorization": key, "User-Agent": "Clipsurge"})
        data = json.loads(urllib.request.urlopen(req, timeout=20).read())
    except Exception as e:
        log(f"B-roll search failed for \"{q}\": {type(e).__name__}"); return None
    for v in data.get("videos") or []:
        if (v.get("duration") or 0) < 2: continue
        files = [f for f in v.get("video_files") or [] if f.get("link") and (f.get("width") or 0) >= 540 and (f.get("file_type") or "").endswith("mp4")]
        if not files: continue
        f = min(files, key=lambda f: abs(min(f["width"], f["height"] or f["width"]) - 1080))
        out = BROLL_CACHE / f"pexels_{v['id']}_{f.get('id', 0)}.mp4"
        if not out.exists():
            try:
                tmp = out.with_suffix(".part")
                with urllib.request.urlopen(urllib.request.Request(f["link"], headers={"User-Agent": "Clipsurge"}), timeout=60) as r, open(tmp, "wb") as fh:
                    while True:
                        b = r.read(1 << 16)
                        if not b: break
                        fh.write(b)
                tmp.replace(out)
            except Exception as e:
                log(f"B-roll download failed: {type(e).__name__}"); continue
        return {"path": out, "credit": f"Pexels / {(v.get('user') or {}).get('name', '')}".strip(" /"), "url": v.get("url")}
    return None

def broll_sources(plan, shape, log=print):
    cfg = settings.get().get("look") or {}
    out = []
    for it in plan:
        f = _from_folder(it["q"], cfg.get("broll_dir"))
        src = {"path": f, "credit": "your folder"} if f else _from_pexels(it["q"], cfg.get("pexels_key"), shape, log)
        if src: out.append({**it, **src})
        else: log(f"B-roll: nothing found for \"{it['q']}\"")
    return out

# ---------------------------------------------------------------- overlay pass (B-roll under the captions, emoji over them)
def decorate(raw, out, W, H, ass_name, broll, emojis, emoji_y, dur, work, enc):
    cmd = ["-i", raw.name]; fc = []; cur = "[0:v]"; n = 1
    for k, b in enumerate(broll):
        cmd += ["-stream_loop", "-1", "-t", f"{b['d']:.2f}", "-i", str(Path(b["path"]).resolve())]
        t, d = b["t"], b["d"]
        fc.append(f"[{n}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,format=yuva420p,"
                  f"fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st={max(0, d - 0.25):.2f}:d=0.25:alpha=1,setpts=PTS-STARTPTS+{t:.3f}/TB[b{k}]")
        fc.append(f"{cur}[b{k}]overlay=0:0:eof_action=pass:enable='between(t,{t:.3f},{t + d:.3f})'[o{k}]"); cur = f"[o{k}]"; n += 1
    if ass_name:
        fc.append(f"{cur}ass=filename={ass_name}[as]"); cur = "[as]"
    for k, (t0, t1, png) in enumerate(emojis):
        cmd += ["-loop", "1", "-t", f"{dur:.2f}", "-i", Path(png).name]
        fc.append(f"[{n}:v]format=rgba,fade=t=in:st={t0:.2f}:d=0.15:alpha=1,fade=t=out:st={max(t0, t1 - 0.15):.2f}:d=0.15:alpha=1[e{k}]")
        fc.append(f"{cur}[e{k}]overlay=(W-w)/2:{int(emoji_y)}:enable='between(t,{t0:.2f},{t1:.2f})':shortest=1[x{k}]"); cur = f"[x{k}]"; n += 1
    fc.append(f"{cur}format=yuv420p[v]")
    cmd += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "0:a?", "-c:a", "copy", "-t", f"{dur:.3f}"] + enc + ["-movflags", "+faststart", out.name]
    _run(cmd, cwd=work)
    return out
