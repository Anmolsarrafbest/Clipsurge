# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Stages 1-3: get video, transcribe, find moments."""
import json, re, shutil, subprocess
from pathlib import Path
import numpy as np
from .config import FFMPEG, FFPROBE, WHISPER_MODEL
from . import llm, settings, learn, semantic
from .progress import fmt_time
from .workload import encode_video, watched_ffmpeg

# ---------- 1. ingest ----------
def probe(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json",
                          "-show_format", "-show_streams", str(path)],
                         capture_output=True, text=True, timeout=30).stdout
    j = json.loads(out)
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    return {"duration": float(j["format"]["duration"]),
            "width": int(v["width"]), "height": int(v["height"])}

def probe_sound(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", str(path)], capture_output=True, text=True, timeout=30).stdout
    return float(json.loads(out)["format"]["duration"])

def source_meta(info, src=""):
    """Who made the video and when, from the site's own data (title, channel, game, date, thumbnail, chapters)."""
    from . import extras
    tk = extras.twitch_kind(info.get("webpage_url") or src)
    ch = [{"title": c.get("title"), "start": c.get("start_time"), "end": c.get("end_time")} for c in (info.get("chapters") or [])[:40] if c.get("title")]
    games = list(dict.fromkeys(c["title"] for c in ch)) if tk else []
    channel = (info.get("creator") if tk == "clip" else None) or info.get("channel") or info.get("uploader") or ""
    return {"site": (info.get("extractor_key") or "").replace("Vod", "").replace("Clips", "") or None, "kind": tk or ("video" if info.get("extractor_key") else None),
            "channel": channel, "channel_url": info.get("channel_url") or info.get("uploader_url") or (f"https://www.twitch.tv/{channel}" if tk and channel else None),
            "clipped_by": info.get("uploader") if tk == "clip" else None, "timestamp": info.get("timestamp"),
            "views": info.get("view_count"), "thumbnail": info.get("thumbnail"), "url": info.get("webpage_url") or src,
            "games": games[:5], "chapters": ch, "was_live": bool(info.get("was_live"))}

def _ingest_light(src, jobdir, log, T, y, info, hook):
    """Save space: download only the sound; remember the picture's stream for later. Returns (sound_path, title, info)."""
    import yt_dlp
    from . import remote
    s = remote.resolve(src)                      # fresh format choice (the full-download format is not the one to stream)
    (jobdir / "stream.json").write_text(json.dumps(s), "utf-8")
    for p in jobdir.glob("source.*.part"):      # a full download started before Save space applied: not needed
        try: p.unlink()
        except OSError: pass
    log("Save space: downloading only the sound now. Clipsurge fetches just the seconds of picture each clip needs later.")
    opts = {**y.params, "format": "ba[ext=m4a]/ba/b", "outtmpl": str(jobdir / "sound.%(ext)s"), "progress_hooks": [hook], "postprocessor_hooks": []}
    opts.pop("merge_output_format", None)
    with yt_dlp.YoutubeDL(opts) as y2:
        y2.extract_info(src, download=True)
    files = [p for p in jobdir.glob("sound.*") if p.suffix not in (".part", ".json", ".ytdl")]
    if not files: raise RuntimeError("download produced no sound file")
    li = {"duration": probe_sound(files[0]), "width": s["width"], "height": s["height"], "light": True, "full_size": s.get("size") or 0}
    (jobdir / "light.json").write_text(json.dumps({**li, "title": info.get("title")}), "utf-8")
    if T:
        for n in ("Download video", "Download audio", "Merge"): T.done(n, "sound only (Save space)" if n == "Download audio" else "skipped (Save space)")
    return files[0], info.get("title"), li

def _source_version(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ino]


def checked_source(jobdir, video=None):
    """Bind a local job's cached analysis and edits to one source version."""
    ref = Path(jobdir) / "source_ref.json"
    if not ref.is_file():
        return video
    data = json.loads(ref.read_text("utf-8"))
    original = Path(data["path"]).resolve()
    current = _source_version(original)
    expected = data.get("version")
    # Older links recorded only a path. A later write makes their caches suspect.
    changed = current != expected if expected is not None else current[1] > ref.stat().st_mtime_ns
    if changed or (video is not None and Path(video).resolve() != original):
        raise RuntimeError("The linked video changed. Create a new job for this recording before selecting clips.")
    return original


def ingest(src, jobdir, log, T=None):
    jobdir = Path(jobdir)
    title = None
    snd = [p for p in jobdir.glob("sound.*") if p.suffix not in (".part", ".json", ".ytdl", ".tmp")]
    if snd and (jobdir / "light.json").exists() and not list(jobdir.glob("*.part")):     # resume a Save space job
        li = json.loads((jobdir / "light.json").read_text("utf-8")); li.pop("title", None)
        if T:
            for n in ("Read video info", "Download video", "Download audio", "Merge"): T.done(n, "already done")
        return snd[0], None, li
    ref_file = jobdir / "source_ref.json"
    if ref_file.exists():
        ref_p = checked_source(jobdir)
        info = probe(ref_p)
        if T:
            for n in ("Read video info", "Download video", "Download audio", "Merge", "Read file", "Copy file"):
                T.done(n, "already done")
        return ref_p, None, info
    have = [p for p in jobdir.glob("source.*") if p.suffix not in (".part", ".json", ".ytdl", ".tmp")]
    if have and not list(jobdir.glob("*.part")):          # resume: download already finished
        try:
            info = probe(have[0])
            if T:
                for n in ("Read video info", "Download video", "Download audio", "Merge", "Read file", "Copy file"):
                    T.done(n, "already done")
            return have[0], None, info
        except Exception:
            pass
    for p in jobdir.glob("*.part"):                       # stale partial download: yt-dlp resumes it
        pass
    if re.match(r"^https?://", src):
        import yt_dlp
        from .progress import fmt_bytes, fmt_time
        h = int(settings.get()["video"].get("max_height", 1080))
        T and T.set("Read video info", None, "Contacting the site")
        log("Downloading with yt-dlp...")

        def hook(d):
            if not T: return
            T.check()
            kind = "Download video" if (d.get("info_dict") or {}).get("vcodec") not in (None, "none") else "Download audio"
            if d["status"] == "downloading":
                got = d.get("downloaded_bytes") or 0
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                sp = d.get("speed"); eta = d.get("eta")
                det = f"{fmt_bytes(got)} of {fmt_bytes(tot)}" if tot else fmt_bytes(got)
                if sp: det += f" · {fmt_bytes(sp)}/s"
                if eta: det += f" · {fmt_time(eta)} left"
                T.set(kind, (got / tot) if tot else None, det)
            elif d["status"] == "finished":
                T.done(kind, "done")

        def pp(d):
            if T and d.get("postprocessor") in ("Merger", "FFmpegMerger", "VideoConvertor"):
                (T.set if d["status"] == "started" else T.done)("Merge", *(([None, "Joining video and audio"]) if d["status"] == "started" else []))

        opts = {"outtmpl": str(jobdir / "source.%(ext)s"), "noplaylist": True,
                "format": f"bv*[height<={h}]+ba/b[height<={h}]/b",
                "merge_output_format": "mp4", "quiet": True, "no_warnings": True,
                "ffmpeg_location": str(Path(FFMPEG).parent),
                "progress_hooks": [hook], "postprocessor_hooks": [pp],
                "socket_timeout": 20, "retries": 10, "fragment_retries": 10,
                "http_chunk_size": 10 * 1024 * 1024,      # avoids YouTube throttling stalls
                "throttledratelimit": 50 * 1024,           # stalled below 50 KB/s: yt-dlp gets a fresh address and carries on
                "continuedl": True}
        node = shutil.which("node")
        if node:
            opts["js_runtimes"] = {"node": {"path": node}}
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(src, download=False)
            title = info.get("title")
            try: (jobdir / "meta.json").write_text(json.dumps(source_meta(info, src), ensure_ascii=False), "utf-8")
            except Exception: pass
            T and T.done("Read video info", title or "")
            from . import remote
            size = sum(int(f.get("filesize") or f.get("filesize_approx") or 0) for f in (info.get("requested_formats") or [info]))
            if remote.wanted(info, size=size):
                return _ingest_light(src, jobdir, log, T, y, info, hook)
            y.process_ie_result(info, download=True)
        files = [p for p in jobdir.glob("source.*") if p.suffix not in (".part", ".json", ".ytdl")]
        if not files:
            raise RuntimeError("download produced no file")
        path = files[0]
        if T:
            for n in ("Download video", "Download audio", "Merge"):
                T.done(n)
    else:
        p = Path(src.strip('"'))
        if not p.exists():
            raise FileNotFoundError(src)
        T and T.set("Read file", 0.5, p.name)
        path = p.resolve()
        reference = {"path": str(path), "version": _source_version(path)}
        temporary = ref_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(reference, indent=1), "utf-8")
        temporary.replace(ref_file)
        T and T.done("Read file")
        T and T.done("Copy file", "Linked original file (no copy)")
        title = p.stem
    return path, title, probe(path)

# ---------- 2. transcribe ----------
NON_LATIN = {"ar", "fa", "ur", "he", "ps", "ku", "sd", "ug", "yi", "hi", "bn", "ta", "te", "th", "ru",
             "uk", "bg", "sr", "zh", "ja", "ko", "el", "ka", "hy"}
RTL_LANGS = {"ar", "fa", "ur", "he", "ps", "ku", "sd", "ug", "yi"}
_LAT = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]")
_FOREIGN_AR = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF\u0370-\u03FF\u0400-\u04FF\u0900-\u097F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]")

def clean_transcript(tr):
    """For non-Latin languages (Arabic, Hebrew, Russian...), remove stray English/Latin letters that
    speech models hallucinate. Word positions are kept (emptied, not deleted) so edits stay aligned."""
    if tr.get("language") not in NON_LATIN or not settings.get()["features"].get("native_only", True):
        return tr
    pat = _FOREIGN_AR if tr.get("language") in RTL_LANGS else _LAT
    for w in tr["words"]:
        if pat.search(w["w"]):
            w["w"] = pat.sub("", w["w"]).strip()
        if w["w"] and not re.search(r"\w", w["w"]):
            w["w"] = ""
    for sg in tr["segments"]:
        if pat.search(sg["text"]):
            sg["text"] = re.sub(r"\s+", " ", pat.sub("", sg["text"])).strip()
    return tr

def load_transcript(path):
    return clean_transcript(json.loads(Path(path).read_text("utf-8")))

def extract_audio(video, wav, duration=None, T=None):
    def report(seconds):
        if T and duration:
            fraction = min(1.0, seconds / duration)
            T.set("Extract audio", fraction, f"{int(fraction * 100)}% of the soundtrack")

    encode_video([FFMPEG, "-y", "-v", "error", "-nostdin", "-i", str(video),
                  "-vn", "-af", "highpass=f=80,dynaudnorm=f=150:g=15", "-ac", "1", "-ar", "16000", str(wav)],
                 stage="Audio extraction", on_time=report)


def _collect(it, T, duration):
    out = []
    for sg in it:
        out.append(sg)
        if T and duration:
            T.set("Transcribe speech", sg.end / duration,
                  f"{fmt_time(sg.end)} of {fmt_time(duration)} · {len(out)} phrases")
    return out

LONG_AUDIO = 90 * 60      # longer than this: transcribe in parts
PART = 30 * 60            # seconds per part

def _sample_language(wav, log):
    """Language spoken in 30 s samples at 15%, 50% and 85% of the audio, if at least two agree with confidence."""
    import wave
    try:
        from faster_whisper import WhisperModel
        m = None
        for dev, ct in (("cuda", "float16"), ("cpu", "int8")):
            try: m = WhisperModel("base", device=dev, compute_type=ct); break
            except Exception: m = None
        if m is None: return None
        votes = []
        with wave.open(str(wav)) as wf:
            n, sr = wf.getnframes(), wf.getframerate()
            for f in (0.15, 0.5, 0.85):
                wf.setpos(int(n * f)); x = np.frombuffer(wf.readframes(30 * sr), dtype=np.int16).astype(np.float32) / 32768
                if len(x) < 5 * sr: continue
                lg, p, _ = m.detect_language(x, vad_filter=True)
                if p >= 0.6: votes.append(lg)
        del m
        best = max(set(votes), key=votes.count) if votes else None
        return best if best and votes.count(best) >= 2 else None
    except Exception as e:
        log(f"Language check skipped ({type(e).__name__})"); return None

def _cut_points(wav, n_all, sr):
    """Part edges every PART seconds, each moved to the quietest half second within 30 s so no word is cut."""
    import wave
    import numpy as np
    pts = [0]
    with wave.open(str(wav)) as wf:
        t = PART * sr
        while t < n_all - min(5 * 60, PART // 2) * sr:     # the last part is never tiny
            a = max(0, t - 30 * sr); wf.setpos(a)
            x = np.frombuffer(wf.readframes(60 * sr), dtype=np.int16).astype(np.float32)
            h = sr // 2; k = len(x) // h
            if k: e = np.sqrt((x[:k * h].reshape(k, h) ** 2).mean(1)); t = a + int(np.argmin(e)) * h + h // 2
            pts.append(int(t)); t += PART * sr
    return pts + [n_all]

def _transcribe_parts(model, wav, jobdir, kw, name, T, log):
    """Long audio, part by part. Each finished part is saved at once, so a stopped or failed job picks up at the
    first unfinished part; progress shows from the first minutes instead of after a long silent scan of the whole file."""
    import wave, types
    import numpy as np
    with wave.open(str(wav)) as wf: n_all, sr = wf.getnframes(), wf.getframerate()
    pts = _cut_points(wav, n_all, sr); total = n_all / sr; n = len(pts) - 1
    pdir = jobdir / "transcript_parts"; pdir.mkdir(exist_ok=True)
    tag = re.sub(r"[^a-z0-9]+", "-", f"{name}-{kw.get('language') or 'auto'}".lower())
    log(f"Long video: transcribing in {n} parts of about {PART // 60} minutes; finished parts are kept if the job stops")
    lang = kw.get("language"); segs = []
    for k in range(n):
        f = pdir / f"{tag}-{k:03d}-{pts[k]}-{pts[k + 1]}.json"
        if f.exists():
            d = json.loads(f.read_text("utf-8"))
        else:
            with wave.open(str(wav)) as wf:
                wf.setpos(pts[k]); x = np.frombuffer(wf.readframes(pts[k + 1] - pts[k]), dtype=np.int16).astype(np.float32) / 32768
            off = pts[k] / sr; out = []
            it, info = model.transcribe(x, **{**kw, "language": lang})
            for sg in it:
                out.append({"start": sg.start + off, "end": sg.end + off, "text": sg.text, "avg_logprob": sg.avg_logprob,
                            "no_speech_prob": sg.no_speech_prob, "compression_ratio": sg.compression_ratio,
                            "words": [{"word": w.word, "start": w.start + off, "end": w.end + off, "probability": w.probability} for w in (sg.words or [])]})
                if T: T.set("Transcribe speech", min(1.0, (sg.end + off) / total), f"Part {k + 1} of {n} · {fmt_time(sg.end + off)} of {fmt_time(total)}")
            d = {"language": info.language, "segments": out}
            f.write_text(json.dumps(d), "utf-8")
        lang = lang or d["language"]            # the first part decides the language for the rest
        segs += d["segments"]
        if T: T.set("Transcribe speech", pts[k + 1] / n_all, f"Part {k + 1} of {n} done · {fmt_time(pts[k + 1] / sr)} of {fmt_time(total)}")
    ns = types.SimpleNamespace
    raw = [ns(**{**s, "words": [ns(**w) for w in s["words"]]}) for s in segs]
    return raw, ns(language=lang or "en")

ACTIVE = {}          # what is loaded right now (read by the "Loaded models" page)

def transcribe_coop(video, tracks, device="cuda"):
    """Use an explicit two-player mapping without reusing mixed-audio caches."""
    from GameplayAutomation.tools import voice_analysis
    if 0 in tracks.values():
        raise ValueError("Stream zero is reserved for gameplay")
    return voice_analysis.transcribe(video,tracks,device)


def transcribe(video, jobdir, log, T=None, duration=None, lang_req=None, model_req=None):
    jobdir = Path(jobdir)
    checked_source(jobdir, video)
    cache = jobdir / "transcript.json"
    cached = json.loads(cache.read_text("utf-8")) if cache.exists() else None
    if cached and ((model_req and cached.get("model") != model_req) or (lang_req and cached.get("lang_req") != lang_req)):
        cached = None                                  # user asked for a different model/language
    if cached:
        if T:
            for n in ("Extract audio", "Load speech model", "Transcribe speech"):
                T.done(n, "already done")
        return clean_transcript(cached)
    wav = jobdir / "audio.wav"
    extract_audio(video, wav, duration, T)
    T and T.done("Extract audio")
    import wave
    import numpy as np
    from faster_whisper import WhisperModel
    with wave.open(str(wav)) as wf:
        n_all, sr = wf.getnframes(), wf.getframerate()
        long_audio = n_all / sr > LONG_AUDIO
        audio = None if long_audio else np.frombuffer(wf.readframes(n_all), dtype=np.int16).astype(np.float32) / 32768
    ts = settings.get()["transcribe"]
    req = lang_req or ts.get("language", "auto")
    lang = None if req in ("auto", "", None) else req
    from . import models
    want = model_req or ts.get("model") or WHISPER_MODEL
    if lang is None and want in (None, "", "auto"):
        # "auto" language: find it first with a tiny model on three short samples. English then gets the fast
        # English model (about 3x quicker than the all-language one: an hour saved on a 24 hour stream)
        T and T.set("Load speech model", None, "Finding the spoken language")
        found = _sample_language(wav, log)
        if found == "en": lang = "en"; log("Spoken language: English (found from three samples)")
    pl = models.whisper_plan(want, lang)
    name = pl["model"]
    kw = dict(word_timestamps=True, vad_filter=True, language=lang, condition_on_previous_text=False, beam_size=5,
              vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200))
    log("Speech: " + pl["reason"])
    raw = None
    ACTIVE["speech"] = {"name": name, "device": "GPU" if pl["device"] == "cuda" else "CPU"}
    if pl["device"] == "cuda":
        try:
            T and T.set("Load speech model", None, f"Loading {name} on the GPU ({pl['compute_type']})")
            model = WhisperModel(pl["repo"], device="cuda", compute_type=pl["compute_type"])
            T and T.done("Load speech model", f"{name} on GPU")
            if long_audio: raw, info = _transcribe_parts(model, wav, jobdir, kw, name, T, log)
            else:
                segs_iter, info = model.transcribe(audio, **kw)
                raw = _collect(segs_iter, T, duration)
        except Exception as e:
            log(f"GPU failed ({type(e).__name__}), using CPU")
            try: del model
            except Exception: pass
    if raw is None:
        T and T.set("Load speech model", None, f"Loading {name} on the CPU")
        model = WhisperModel(pl["repo"], device="cpu", compute_type="int8", cpu_threads=pl["cpu_threads"])
        T and T.done("Load speech model", f"{name} on CPU")
        if long_audio: raw, info = _transcribe_parts(model, wav, jobdir, kw, name, T, log)
        else:
            segs_iter, info = model.transcribe(audio, **kw)
            raw = _collect(segs_iter, T, duration)
    try: del model
    except Exception: pass
    import gc; gc.collect(); ACTIVE.pop("speech", None)                # hand the memory back as soon as the speech step is done
    segs, words = [], []
    dropped = repaired = 0
    for s in raw:
        bad = ((s.avg_logprob < -1.0 and s.no_speech_prob > 0.4) or s.compression_ratio > 2.4 or s.no_speech_prob > 0.85
               or (s.avg_logprob < -1.4) or looping(s.text))
        if bad:
            dropped += 1
            continue
        segs.append({"s": s.start, "e": s.end, "text": s.text.strip()})
        ws, fixed = repair_word_times(s.start, s.end, [(w.word.strip() if (w.probability or 0) >= 0.15 else "", w.start, w.end) for w in (s.words or [])])
        repaired += fixed
        for t, a, b in ws: words.append({"w": t, "s": a, "e": b})
    if repaired: log(f"Fixed the word timing in {repaired} phrases so captions stay in sync")
    if dropped:
        log(f"Skipped {dropped} unclear phrases (noise, music or overlapping voices)")
    out = {"language": info.language, "segments": segs, "words": words, "model": name, "lang_req": req}
    checked_source(jobdir, video)
    cache.write_text(json.dumps(out), "utf-8")
    return clean_transcript(out)

def repair_word_times(seg_start, seg_end, words):
    """Fix word timing inside one speech segment. Some speech models (the Arabic dialect ones especially) return many
    zero-length words or one word stretched over seconds. When a segment looks like that, spread its words over the
    segment by letter count. Segments with healthy timing are left exactly as they are. words: list of (text, start, end)."""
    n = len(words)
    if n < 3 or seg_end - seg_start < 0.3: return [(t, s, e) for t, s, e in words], False
    zero = sum(1 for _, s, e in words if e - s < 0.02); long_ = any(e - s > max(2.5, (seg_end - seg_start) * 0.5) for _, s, e in words)
    backwards = any(words[i + 1][1] < words[i][1] - 0.01 for i in range(n - 1))
    if zero / n < 0.12 and not long_ and not backwards: return [(t, s, e) for t, s, e in words], False
    wt = [max(1, len(t.strip(" ,.!?؟،")) ) for t, _, _ in words]; tot = float(sum(wt)); span = seg_end - seg_start; acc = 0.0; out = []
    for (t, _, _), k in zip(words, wt):
        out.append((t, round(seg_start + span * acc / tot, 3), round(seg_start + span * (acc + k) / tot, 3))); acc += k
    return out, True

def looping(text):
    """True when a segment is the model stuck repeating itself ("خلصت. خلصت. خلصت.")."""
    t = re.findall(r"\w+", text.lower())
    return len(t) >= 6 and len(set(t)) / len(t) < 0.34

# ---------- 3. find moments ----------
def audio_energy(video):
    """RMS loudness per second. Read a minute at a time, so a 24 hour stream needs a few MB, not gigabytes."""
    command = [FFMPEG, "-v", "error", "-nostdin", "-i", str(video), "-vn", "-ac", "1",
               "-ar", "8000", "-f", "s16le", "-"]
    out, sec = [], 8000 * 2
    with watched_ffmpeg(command, "Audio analysis") as (process, advance):
        while buf := process.stdout.read(sec * 60):
            advance()
            n = len(buf) // sec
            if n:
                a = np.frombuffer(buf[:n * sec], dtype=np.int16).astype(np.float32) / 32768
                out.append(np.sqrt((a.reshape(n, 8000) ** 2).mean(axis=1)))
    if process.returncode:
        raise RuntimeError("FFmpeg failed during audio analysis")
    return np.concatenate(out) if out else np.zeros(1)

HYPE = re.compile(r"\b(no way|oh my god|omg|insane|crazy|unbelievable|what the|holy|wow|"
                  r"never|secret|nobody|everyone|biggest|worst|best|mistake|truth|"
                  r"shocking|incredible|wait|actually|honestly|literally|million|"
                  r"love|hate|hilarious|funny|laugh|scary|impossible|"
                  r"bhai|arre|arey|oye|abey|abe|kya baat|kya hi|pagal|khatam|"
                  r"mar gaya|maar|maara|bach gaya|bacha|bhago|bhaag|nikal|ruko|"
                  r"dekho|suno|sach me|sachchi|maza|mazaa|hatt|baap re|oh bhai|clutch|op)\b|"
                  r"(?:भाई|अरे|ओये|क्या बात|पागल|खत्म|मर गया|मार|मारा|बच गया|बचा|"
                  r"भागो|भाग|निकल|रुको|देखो|सुनो|सच में|मज़ा|मजा|हट|बाप रे|हे भगवान|ओ भाई)", re.I)
HOOK = re.compile(r"^(why|how|what|did you|have you|nobody|everyone|the (secret|truth|biggest)|"
                  r"here'?s|stop|never|you (won'?t|need|should)|imagine|"
                  r"kya|kaise|kyu|kyon|kab|kahan|kaun|suno|dekho|bhai|arre|arey|"
                  r"क्या|कैसे|क्यों|कब|कहाँ|कौन|सुनो|देखो|भाई|अरे)", re.I)

MODES = {  # peak, mean, keywords, speech-rate, hook
    "auto":     (0.30, 0.15, 0.20, 0.20, 0.15),
    "gaming":   (0.50, 0.25, 0.10, 0.10, 0.05),
    "podcast":  (0.15, 0.10, 0.30, 0.25, 0.20),
    "tutorial": (0.10, 0.10, 0.25, 0.25, 0.30),
}

_W = re.compile(r"[a-z0-9']+")
_SKIP = set("the a an and or of to in on is it that this for with as at by be are was were i you he she we they my your when where who what moments moment clips clip parts part scenes scene any all find look show".split())

def _toks(t):
    return {w for w in _W.findall(t.lower()) if w not in _SKIP and len(w) > 2}

def _prompt_overlap(text, brief):
    """Weak signal from the long description: share of the candidate's content words that the
    creator's own paragraph also uses."""
    pt = _toks(brief.get("prompt", ""))
    w = _toks(text)
    return len(pt & w) / max(4, len(w)) if pt and w else 0.0

def _brief_match(text, brief):
    """Returns (best idea or '', 0..1 strength, avoided?). Plain word overlap: no AI needed."""
    words = _toks(text)
    best, bs = "", 0.0
    for idea in brief.get("ideas", []):
        t = _toks(idea)
        if t:
            sc = len(t & words) / len(t)
            if sc > bs: best, bs = idea, sc
    avoided = any(_toks(a) and len(_toks(a) & words) >= max(1, len(_toks(a)) // 2 + len(_toks(a)) % 2)
                  for a in brief.get("avoid", []))
    return (best if bs >= 0.34 else ""), bs, avoided

def _pct(x):
    """Rank of each value from 0 (lowest) to 1 (highest). Equal values share the same rank (their average), so
    ties never favour whichever moment comes later in the video, and the result is the same on every computer."""
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        return np.ones(len(x))
    order = np.argsort(x, kind="stable"); xs = x[order]
    ranks = np.empty(len(x)); i = 0
    while i < len(x):
        j = i
        while j + 1 < len(x) and xs[j + 1] - xs[i] <= 1e-9 * max(1.0, abs(xs[i])): j += 1
        ranks[order[i:j + 1]] = (i + j) / 2; i = j + 1
    return ranks / (len(x) - 1)

_LAST = []

def parse_time(s):
    """'1:02:03', '62:03', '3723' or '3723.5' -> seconds, else None."""
    s = str(s or "").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)?|\d+(?::\d{1,2}){1,2}(?:\.\d+)?", s): return None
    v = 0.0
    for part in s.split(":"): v = v * 60 + float(part)
    return v

def parse_range(s):
    """'1:00:00-1:30:00' or '1:00:00 to 1:30:00' -> [start, end] seconds, else None."""
    m = re.fullmatch(r"\s*([\d:.]+)\s*(?:-|\u2013|to)\s*([\d:.]+)\s*", str(s or ""), re.I)
    if not m: return None
    a, b = parse_time(m.group(1)), parse_time(m.group(2))
    return [a, b] if a is not None and b is not None and b - a >= 10 else None

def _local_z(x, win=1800):
    """How far each second stands out from the `win` seconds around it (rolling mean and spread)."""
    x = np.asarray(x, float); n = len(x)
    if n < 2: return np.zeros(n)
    c1 = np.concatenate([[0.0], np.cumsum(x)]); c2 = np.concatenate([[0.0], np.cumsum(x * x)])
    i = np.arange(n); a = np.clip(i - win // 2, 0, n); b = np.clip(i + win // 2 + 1, 0, n); k = b - a
    m = (c1[b] - c1[a]) / k; v = np.maximum((c2[b] - c2[a]) / k - m * m, 0)
    return (x - m) / (np.sqrt(v) + 1e-6)

SEM_MAX = 4000      # moments read by the meaning model (a 24 hour stream has 30 000+)

def find_moments(video, tr, duration, mode, count, minlen, maxlen, log, extra=None, T=None, energy=None, brief=None, project=None, lang=None, opts=None, sig=None):
    sig = sig or {}
    opts = opts or {}
    rng = opts.get("range")
    if rng and len(rng) == 2 and rng[1] > rng[0]:          # only look inside this part of the video
        tr = dict(tr, segments=[s for s in tr.get("segments", []) if s["s"] >= rng[0] - 1 and s["e"] <= rng[1] + 1],
                  words=[w for w in tr.get("words", []) if rng[0] - 1 <= w["s"] <= rng[1] + 1])
        log(f"Looking only between {int(rng[0]) // 60}:{int(rng[0]) % 60:02d} and {int(rng[1]) // 60}:{int(rng[1]) % 60:02d}")
    if energy is None:
        T and T.set("Loudness map", None, "Measuring volume second by second")
        energy = audio_energy(video)
        T and T.done("Loudness map")
    T and T.set("Score moments", 0.1, "Building candidate clips")
    long_v = duration > LONG_AUDIO
    if long_v:          # a long stream gets louder and quieter and its chat busier and calmer over the hours: judge each
        # moment against the half hour around it, or the loudest hour wins every pick
        energy = np.asarray(energy, float); z = _local_z(energy)
        extra = [_local_z(np.asarray(ex, float)) for ex in (extra or [])]
        log("Long video: loudness and chat are compared with the half hour around each moment")
    else:
        z = (energy - energy.mean()) / (energy.std() + 1e-6)
    for ex in (extra or []):   # chat spikes, on-screen text hits
        n = min(len(z), len(ex))
        z[:n] = z[:n] + ex[:n]
    segs = tr["segments"]
    if sum(len(s["text"].split()) for s in segs) < 20:   # no speech: fixed chunks
        segs = [{"s": t, "e": min(t + 4.0, duration), "text": ""}
                for t in np.arange(0, duration, 4.0)]
    cands = []
    for i, sg in enumerate(segs):
        s = sg["s"]
        j = i
        while j < len(segs) and segs[j]["e"] - s < minlen:
            j += 1
        if j >= len(segs):
            break
        while j > i and segs[j]["e"] - s > maxlen:
            j -= 1
        e = segs[j]["e"]
        if e - s < minlen * 0.7 or e - s > maxlen:
            continue
        text = " ".join(x["text"] for x in segs[i:j + 1]).strip()
        zz = z[int(s): int(e) + 1]
        if len(zz) == 0:
            continue
        ext = 0.0
        for ex in (extra or []):
            seg_ex = ex[int(s): int(e) + 1]
            if len(seg_ex): ext = max(ext, float(seg_ex.max()))
        def _mx(a): seg_a = a[int(s): int(e) + 1] if a is not None else []; return float(np.max(seg_a)) if len(seg_a) else 0.0
        def _mn(a): seg_a = a[int(s): int(e) + 1] if a is not None else []; return float(np.mean(seg_a)) if len(seg_a) else 0.0
        cands.append({"s": max(0, s - 0.15), "e": min(duration, e + 0.35), "text": text, "ext": ext, "len": e - s,
                      "snd": _mx(sig.get("sound")), "mot": _mn(sig.get("motion")),
                      "peak": float(zz.max()), "mean": float(zz.mean()),
                      "kw": min(1.0, len(HYPE.findall(text)) / 3),
                      "wps": len(text.split()) / (e - s),
                      "hook": 1.0 if HOOK.search(segs[i]["text"]) or "?" in segs[i]["text"] else 0.0})
    # Event-anchored candidates: catch silent kills, big damage, cutscenes, or laughter outside speech boundaries
    n_sec = int(duration) + 1
    ev_drive = np.zeros(n_sec, dtype=np.float32)
    for key, wt in (("ocr_kill", 2.0), ("ocr_damage", 1.6), ("cutscene", 1.3), ("flash", 1.0), ("ocr_story", 0.7), ("sound_laugh", 1.2)):
        arr = sig.get(key)
        if arr is not None and len(arr):
            m = min(n_sec, len(arr))
            ev_drive[:m] += np.asarray(arr[:m], dtype=np.float32) * wt
    for mkey in ("menu", "ocr_menu"):
        arr = sig.get(mkey)
        if arr is not None and len(arr):
            m = min(n_sec, len(arr))
            ev_drive[:m] -= np.asarray(arr[:m], dtype=np.float32) * 1.5
    if ev_drive.max() > 0.7:
        win_len = min(maxlen, max(minlen, (minlen + maxlen) * 0.45))
        order = np.argsort(-ev_drive, kind="stable")
        picked_t = []
        for t_pk in order:
            if ev_drive[t_pk] <= 0.7:
                break
            if any(abs(int(t_pk) - pt) < minlen * 0.6 for pt in picked_t):
                continue
            cs = max(0.0, float(t_pk) - win_len * 0.6)
            ce = min(float(duration), cs + win_len)
            cs = max(0.0, ce - win_len)
            if ce - cs < minlen * 0.7:
                continue
            # Skip if an existing speech candidate already centers near this peak
            if any(c["s"] + 2.0 <= t_pk <= c["e"] - 2.0 for c in cands):
                picked_t.append(int(t_pk))
                continue
            zz = z[int(cs): int(ce) + 1]
            if len(zz) == 0:
                continue
            ext = 0.0
            for ex in (extra or []):
                seg_ex = ex[int(cs): int(ce) + 1]
                if len(seg_ex): ext = max(ext, float(seg_ex.max()))
            def _mx2(a): seg_a = a[int(cs): int(ce) + 1] if a is not None else []; return float(np.max(seg_a)) if len(seg_a) else 0.0
            def _mn2(a): seg_a = a[int(cs): int(ce) + 1] if a is not None else []; return float(np.mean(seg_a)) if len(seg_a) else 0.0
            txt = " ".join(x["text"] for x in segs if x["e"] >= cs and x["s"] <= ce).strip()
            cands.append({"s": cs, "e": ce, "text": txt, "ext": ext, "len": ce - cs,
                          "snd": _mx2(sig.get("sound")), "mot": _mn2(sig.get("motion")),
                          "peak": float(zz.max()), "mean": float(zz.mean()),
                          "kw": min(1.0, len(HYPE.findall(txt)) / 3),
                          "wps": len(txt.split()) / max(1.0, ce - cs),
                          "hook": 1.0 if txt and (HOOK.search(txt) or "?" in txt) else 0.0})
            picked_t.append(int(t_pk))
            if len(picked_t) >= 24:
                break
    if not cands:
        raise RuntimeError("video too short or silent to find moments")
    w = MODES.get(mode, MODES["auto"])
    cols = [_pct([c[k] for c in cands]) for k in ("peak", "mean", "kw", "wps")]
    hooks = np.array([c["hook"] for c in cands])
    for n, c in enumerate(cands):
        c["heur"] = 100 * (w[0] * cols[0][n] + w[1] * cols[1][n] + w[2] * cols[2][n]
                           + w[3] * cols[3][n] + w[4] * hooks[n])
    brief = brief or {}
    sem_on = opts.get("semantic", settings.get()["features"].get("semantic", True))
    sem_i = np.zeros(len(cands)); sem_g = np.zeros(len(cands))
    scands = cands                                     # long videos: the meaning model reads only the most promising moments
    if sem_on and len(cands) > SEM_MAX:
        sidx = np.sort(np.argsort([-c["heur"] for c in cands], kind="stable")[:SEM_MAX]); scands = [cands[q] for q in sidx]
        log(f"Long video: reading the meaning of the {SEM_MAX} most promising of {len(cands)} moments")
    if sem_on:                                          # what the words MEAN, in any language
        try:
            T and T.set("Score moments", 0.3, "Reading what each moment is about")
            raw = semantic.interest([c["text"] for c in scands]) if any(c["text"] for c in scands) else np.zeros(len(scands))
            sem_i = _pct(raw); sw = float(opts.get("sem_weight", settings.get()["features"].get("sem_weight", 0.0)))   # off: the benchmark found no gain
            if sw > 0:
                for n, c in enumerate(scands): c["heur"] = (1 - sw) * c["heur"] + sw * 100 * sem_i[n]
            try:
                from . import competitors
                kws = (competitors.hints() or {}).get("keywords") or []
            except Exception: kws = []
            if kws and any(c["text"] for c in scands):             # words that did well for similar channels: a small nudge, never the main reason
                sg_ = semantic.goal_match([c["text"] for c in scands], [" ".join(kws)])
                for n, c in enumerate(scands): c["heur"] = c["heur"] + 10 * sg_[n]
                log("Competitor hints applied: " + ", ".join(kws[:5]))
            try:
                from . import comptext, competitors
                ts = comptext.score([c["text"] for c in scands], [c["e"] - c["s"] for c in scands]) if competitors.text_model_on() else None
            except Exception: ts = None
            if ts is not None and len(ts) == len(scands):          # how much the words sound like standout shorts of similar channels (only used after passing its check)
                pt = _pct(ts)
                for n, c in enumerate(scands): c["heur"] = float(c["heur"] + 8 * (2 * pt[n] - 1))
                log("Competitor transcript model applied to " + str(len(scands)) + " moments")
            goals = list(brief.get("ideas", [])) + ([brief["prompt"]] if brief.get("prompt") else [])
            if goals:
                sem_g = semantic.goal_match([c["text"] for c in scands], goals)
                avoid = semantic.goal_match([c["text"] for c in scands], list(brief.get("avoid", [])))
                for n, c in enumerate(scands): c["heur"] = c["heur"] + 30 * sem_g[n] - 35 * avoid[n]
        except Exception as e:
            log(f"Meaning scoring skipped: {type(e).__name__}"); sem_i = np.zeros(len(scands)); sem_g = np.zeros(len(scands))
    if scands is not cands:                            # back to one value per moment (0 for the ones not read)
        def _full(v):
            v = np.asarray(v, float)
            if len(v) == len(cands): return v          # never computed for the subset (no goals set, or the step was off)
            f = np.zeros(len(cands)); f[sidx] = v; return f
        sem_i, sem_g = _full(sem_i), _full(sem_g)
    for key, col in (("snd", "snd_weight"), ("mot", "mot_weight")):       # sound events and picture motion, when the signal is available
        ww = float(opts.get(col, settings.get()["features"].get(col, 0.0)))
        if ww > 0 and any(c[key] for c in cands):
            pc = _pct([c[key] for c in cands])
            for n, c in enumerate(cands): c["heur"] = (1 - ww) * c["heur"] + ww * 100 * pc[n]
    # Visual & sound-event fusion (kills, big damage, cutscenes, laughter) + static/menu penalty
    def _sig_slice(arr, s0, e0, fn):
        if arr is None or not len(arr): return 0.0
        sl = arr[max(0, int(s0)): min(len(arr), int(e0) + 1)]
        return float(fn(sl)) if len(sl) else 0.0
    ocr_tags = sig.get("ocr_tags") or {}
    vis_cols = {}
    for vkey, skey, fn in (("vk", "ocr_kill", np.max), ("vd", "ocr_damage", np.max),
                           ("vc", "cutscene", np.mean), ("vf", "flash", np.max),
                           ("vs", "ocr_story", np.mean), ("vl", "sound_laugh", np.max),
                           ("vsh", "sound_shout", np.max)):
        vals = [_sig_slice(sig.get(skey), c["s"], c["e"], fn) for c in cands]
        vis_cols[vkey] = (vals, _pct(vals) if any(v > 0.05 for v in vals) else np.zeros(len(cands)))
    for n, c in enumerate(cands):
        vk, pk_vk = vis_cols["vk"][0][n], vis_cols["vk"][1][n]
        vd, pk_vd = vis_cols["vd"][0][n], vis_cols["vd"][1][n]
        vc, pk_vc = vis_cols["vc"][0][n], vis_cols["vc"][1][n]
        vf, pk_vf = vis_cols["vf"][0][n], vis_cols["vf"][1][n]
        vs, pk_vs = vis_cols["vs"][0][n], vis_cols["vs"][1][n]
        vl, pk_vl = vis_cols["vl"][0][n], vis_cols["vl"][1][n]
        vsh, pk_vsh = vis_cols["vsh"][0][n], vis_cols["vsh"][1][n]
        vmenu = max(_sig_slice(sig.get("menu"), c["s"], c["e"], np.mean),
                    _sig_slice(sig.get("ocr_menu"), c["s"], c["e"], np.mean))
        c["heur"] += (22.0 * pk_vk * (vk > 0.1) + 18.0 * pk_vd * (vd > 0.1)
                      + 15.0 * pk_vc * (vc > 0.18) + 10.0 * pk_vf * (vf > 0.25)
                      + 8.0 * pk_vs * (vs > 0.1) + 12.0 * pk_vl * (vl > 0.25)
                      + 8.0 * pk_vsh * (vsh > 0.3)
                      - 28.0 * min(1.0, vmenu))
        # Concise visual summary for _llm_rate()
        vnotes = []
        tlist = []
        for sec in range(int(c["s"]), int(c["e"]) + 1):
            for tg in ocr_tags.get(sec, ()):
                if tg not in tlist and len(tlist) < 4: tlist.append(tg)
        if vk > 0.1: vnotes.append("kill/elimination banner")
        if vd > 0.1: vnotes.append("big damage spike")
        if vc > 0.25: vnotes.append("cutscene/HUD-hidden")
        if vf > 0.3: vnotes.append("visual burst/flash")
        if vl > 0.3: vnotes.append("laughter")
        if vmenu > 0.45 and vk <= 0.1 and vd <= 0.1: vnotes.append("mostly static/menu screen")
        if tlist: vnotes.append("on-screen: " + ", ".join(tlist))
        c["visual"] = "; ".join(vnotes)
    has_brief = bool(brief.get("ideas") or brief.get("avoid") or brief.get("prompt"))
    for c in cands: c["_bs"] = c["_po"] = 0.0
    if has_brief:
        for c in cands:
            idea, bs, avoided = _brief_match(c["text"], brief)
            c["_bs"], c["_po"] = bs, _prompt_overlap(c["text"], brief)
            c["idea"] = idea
            c["heur"] = c["heur"] + 35 * bs + 40 * _prompt_overlap(c["text"], brief) - (45 if avoided else 0)
    rngl = max(1.0, maxlen - minlen)
    for n, c in enumerate(cands):                      # the numbers the learner works with (all 0..1)
        c["feat"] = [round(float(v), 3) for v in (cols[0][n], cols[1][n], cols[2][n], cols[3][n], hooks[n], min(1, c["_bs"]),
                                                   min(1, c["_po"] * 3), min(1, max(0, (c["len"] - minlen) / rngl)), min(1, max(0, c["ext"]) / 3), round(float(sem_i[n]), 3), round(float(sem_g[n]), 3),
                                                   round(min(1.0, c["snd"]), 3), round(min(1.0, c["mot"] * 6), 3))]
    for n, c in enumerate(cands): c["_si"] = float(sem_i[n])
    _LAST[:] = cands                                    # kept so the benchmark can study every candidate
    lm = learn.apply(cands, project)
    if lm:
        log(f"Ranking with what Clipsurge learned from your choices ({lm['source']}, {int(lm['alpha']*100)}% weight)")
    # scores are not capped while ranking: capped at 100, many moments tie and the earliest one always won
    cands.sort(key=lambda c: -c["heur"])
    max_raw = max((c["heur"] for c in cands), default=100.0)
    scale = 100.0 / max_raw if max_raw > 100.0 else 1.0
    for c in cands: c["heur_raw"] = c["heur"]; c["heur"] = float(min(100, max(0, c["heur"] * scale)))
    keep = []
    for c in cands:  # non-max suppression
        if all(min(c["e"], k["e"]) - max(c["s"], k["s"]) < 0.2 * (c["e"] - c["s"]) for k in keep):
            keep.append(c)
        if len(keep) >= min(24, max(count * 3, count)):
            break
    if opts.get("complete", settings.get()["features"].get("complete_points", True)):
        sg = [x for x in tr["segments"] if x["text"].strip()]
        if sg:
            emb = None
            if sem_on and opts.get("similar", True):
                try: emb = semantic.embed([x["text"] for x in sg])
                except Exception: emb = None
            grown = 0
            for c in keep:
                ns, ne = complete_point(c["s"] + 0.15, c["e"] - 0.35, sg, minlen, maxlen, duration, emb, opts)
                if abs(ns - (c["s"] + 0.15)) > 0.05 or abs(ne - (c["e"] - 0.35)) > 0.05:
                    grown += 1; c["s"], c["e"] = max(0, ns - 0.15), min(duration, ne + 0.35)
                    c["text"] = " ".join(x["text"] for x in sg if x["s"] >= ns - 0.3 and x["e"] <= ne + 0.3).strip() or c["text"]
            if grown: log(f"Widened {grown} clips so each one covers its whole point")
            thin = []                                              # growing can make neighbours overlap: keep the better one
            for c in keep:
                if all(min(c["e"], k["e"]) - max(c["s"], k["s"]) < 0.3 * (c["e"] - c["s"]) for k in thin): thin.append(c)
            keep = thin
    if opts.get("snap", settings.get()["features"].get("snap_sentences", True)) and tr.get("words"):
        W = tr["words"]; has_punct = sum(1 for w in W if _END.search(w["w"].strip())) > 0.01 * len(W)
        bnd = _boundaries(W, []) if has_punct else _boundaries(W, tr["segments"]); moved = 0
        for c in keep:
            ns, ne, ch = snap_clip(c["s"] + 0.15, c["e"] - 0.35, tr["words"], tr["segments"], minlen, maxlen, duration, bnd)
            if ch:
                moved += 1; c["s"], c["e"] = max(0, ns - 0.15), min(duration, ne + 0.35)
                c["text"] = " ".join(w["w"] for w in tr["words"] if ns - 0.01 <= w["s"] < ne).strip() or c["text"]
        if moved: log(f"Tidied the start and end of {moved} clips so they begin and finish cleanly")
    try:                                                   # what your clip comments taught it: edges and things to avoid
        from . import feedback
        bias = feedback.edge_bias(project)
        if bias != (0.0, 0.0) and tr.get("segments"):
            sgb = [x for x in tr["segments"] if x["text"].strip()]; nb = 0
            for c in keep:
                ns, ne = feedback.apply_bias(c["s"] + 0.15, c["e"] - 0.35, sgb, minlen, maxlen, duration, bias)
                if abs(ns - (c["s"] + 0.15)) > 0.05 or abs(ne - (c["e"] - 0.35)) > 0.05:
                    nb += 1; c["s"], c["e"] = max(0, ns - 0.15), min(duration, ne + 0.35)
                    c["text"] = " ".join(x["text"] for x in sgb if x["s"] >= ns - 0.3 and x["e"] <= ne + 0.3).strip() or c["text"]
            if nb: log(f"Moved the edges of {nb} clips as your comments asked (start {bias[0]:+.1f} s, end {bias[1]:+.1f} s)")
        notes = feedback.notes_for(project)
        if notes: brief = {**brief, "notes": notes}; log(f"Using {len(notes)} of your clip comments when rating moments")
    except Exception as e:
        log(f"Clip comments skipped: {type(e).__name__}")
    T and T.done("Score moments", f"{len(cands)} candidates")
    if T and any(x["name"] == "AI rating" for x in T.subs): T.set("AI rating", None, "Waiting for the model")
    rated = _llm_rate(keep, mode, log, brief)
    if T and any(x["name"] == "AI rating" for x in T.subs): T.done("AI rating", "rated" if rated else "no reply")
    T and T.set("Pick best", 0.5, f"Choosing the top {count}")
    for n, c in enumerate(keep):
        r = rated.get(n)
        if r:
            w = 0.65 if has_brief else 0.5          # with a brief, the AI's judgment counts more
            c["score"] = round((1 - w) * c["heur"] + w * float(r.get("score", c["heur"])))
            if r.get("idea") and not c.get("idea"): c["idea"] = str(r["idea"])[:80]
            c["title"] = r.get("title") or _title(c)
            c["tags"] = r.get("hashtags") or []
        else:
            c["score"] = round(c["heur"])
            c["title"] = _title(c)
            c["tags"] = []
    keep.sort(key=lambda c: -c["score"])
    if opts.get("ai_edges", settings.get()["features"].get("ai_edges", True)) and llm.model_id("rating") and settings.get()["features"]["llm_rating"]:
        sg2 = [x for x in tr["segments"] if x["text"].strip()]; fixed = 0
        T and T.set("Pick best", 0.7, "Checking where each point starts and ends")
        for c in keep[:count]:
            try: r = ai_edges(c, sg2, minlen, maxlen, duration)
            except Exception: r = None
            if r:
                ns, ne = r
                if abs(ns - (c["s"] + 0.15)) > 0.3 or abs(ne - (c["e"] - 0.35)) > 0.3:
                    if tr.get("words"):
                        W = tr["words"]; hp = sum(1 for w in W if _END.search(w["w"].strip())) > 0.01 * len(W)
                        ns, ne, _ = snap_clip(ns, ne, W, tr["segments"], minlen, maxlen, duration, _boundaries(W, []) if hp else _boundaries(W, tr["segments"]))
                    c["s"], c["e"] = max(0, ns - 0.15), min(duration, ne + 0.35); fixed += 1
                    c["text"] = " ".join(x["text"] for x in sg2 if x["s"] >= ns - 0.3 and x["e"] <= ne + 0.3).strip() or c["text"]
        if fixed: log(f"The AI model adjusted where {fixed} clips start or end")
    out = []
    for n, c in enumerate(keep[:count]):
        out.append({"id": n + 1, "start": round(c["s"], 2), "end": round(c["e"], 2),
                    "score": c["score"], "title": c["title"], "tags": c["tags"],
                    "text": c["text"][:400], "visual": c.get("visual", ""), "idea": c.get("idea", ""), "feat": c["feat"], "why": c.get("why"),
                    "lang": lang or "", "mode": mode, "approved": True, "status": "pending"})
    T and T.done("Pick best", f"{len(out)} moments")
    return out

_END = re.compile(r"[.!?؟…。]['\")\]]*$")
_FILLER = {"um", "uh", "uhh", "umm", "erm", "er", "ehm", "hmm", "mm", "mmm", "ah", "eh", "اه", "امم", "ايه"}

def _boundaries(words, segs):
    """Times where a sentence or thought ends (end punctuation, a real pause, or the end of a speech segment) and where the next begins."""
    ends = {round(sg["e"], 2) for sg in segs}
    for i, w in enumerate(words):
        nxt = words[i + 1]["s"] if i + 1 < len(words) else None
        if _END.search(w["w"].strip()) or (nxt is not None and nxt - w["e"] >= 0.6): ends.add(round(w["e"], 2))
    return sorted(ends)

_LEAD = re.compile(r"^\W*(?:and|but|so|because|cause|which|that|that's|that is|then|also|or|well|yeah|yes|no|nope|right|okay|ok|exactly|sure|plus|however|anyway|see|oh|"
                   r"i mean|you know|i thought|it|he|she|they|this|these|those|there|its|it's|he's|she's|they're|him|her|them|his|their)\b", re.I)
_LEAD_AR = re.compile(r"^\W*(?:و|لكن|بس|علشان|عشان|لأن|يعني|طب|ف|اه|أه|ايوه|ايوة|تمام|ماشي|كده|اللي|ده|دي|دا|هو|هي|هم)(?:\s|$)")
_Q = re.compile(r"[?؟]['\")\]]*\s*$")

def _cont(text):
    t = (text or "").strip()
    return bool(_LEAD.match(t) or _LEAD_AR.match(t))

def complete_point(s, e, segs, minlen, maxlen, duration, emb=None, opts=None):
    """Grow a clip so it covers the whole point, using how people actually talk:
    - back up when the clip begins as a reply or with a pronoun ("so why does anybody...", "it will end up...") or right after a question,
    - go on when it ends on a question (the answer follows), a very short line, or when the next line carries on ("and", "so", "okay", "but"),
    - when meaning vectors are available, also take neighbours that are about the same thing.
    Never crosses a real pause (2 s or more), never grows more than 22 s on one side, never passes the allowed length. Returns (start, end)."""
    opts = opts or {}
    if not segs: return s, e
    starts = [x["s"] for x in segs]
    import bisect
    i = max(0, bisect.bisect_right(starts, s + 0.4) - 1); j = max(i, bisect.bisect_right(starts, e - 0.4) - 1)
    lo, hi = segs[i]["s"], segs[j]["e"]; maxgrow = float(opts.get("grow", 22.0)); first, last = i, j
    def gap(a, b): return segs[b]["s"] - segs[a]["e"]
    for _ in range(4):                                          # back up
        if i == 0 or gap(i - 1, i) >= 2.0 or segs[j]["e"] - segs[i - 1]["s"] > maxlen or lo - segs[i - 1]["s"] > maxgrow: break
        need = _cont(segs[i]["text"]) or bool(_Q.search(segs[i - 1]["text"])) or len(segs[i]["text"].split()) < 4
        if not need: break
        i -= 1
    for _ in range(4):                                          # go on
        if j >= len(segs) - 1 or gap(j, j + 1) >= 2.0 or segs[j + 1]["e"] - segs[i]["s"] > maxlen or segs[j + 1]["e"] - hi > maxgrow: break
        need = bool(_Q.search(segs[j]["text"])) or len(segs[j]["text"].split()) < 4 or _cont(segs[j + 1]["text"])
        if not need: break
        j += 1
    if emb is not None and opts.get("similar", True):             # same topic as the core of the clip
        core = emb[first:last + 1].mean(axis=0); core /= (np.linalg.norm(core) + 1e-9)
        base = float(np.mean([emb[k] @ core for k in range(first, last + 1)])); thr = base - float(opts.get("margin", 0.04))
        target = max(float(opts.get("target", 24.0)), minlen)
        while segs[j]["e"] - segs[i]["s"] < target:
            cand = []
            if i > 0 and gap(i - 1, i) < 2.0 and segs[j]["e"] - segs[i - 1]["s"] <= maxlen and lo - segs[i - 1]["s"] <= maxgrow: cand.append((float(emb[i - 1] @ core), "b"))
            if j < len(segs) - 1 and gap(j, j + 1) < 2.0 and segs[j + 1]["e"] - segs[i]["s"] <= maxlen and segs[j + 1]["e"] - hi <= maxgrow: cand.append((float(emb[j + 1] @ core), "f"))
            cand = [c for c in cand if c[0] >= thr]
            if not cand: break
            if max(cand)[1] == "b": i -= 1
            else: j += 1
    return segs[i]["s"], segs[j]["e"]

def ai_edges(c, sg, minlen, maxlen, duration):
    """Ask the connected AI model where this clip's point really starts and ends, shown the speech around it. The model only
    picks line numbers (never times), the choice must stay on the same moment, and it falls back to the original on anything odd."""
    from . import llm
    import bisect
    starts = [x["s"] for x in sg]
    i = max(0, bisect.bisect_right(starts, c["s"] + 0.5) - 1); j = max(i, bisect.bisect_right(starts, c["e"] - 0.5) - 1)
    a, b = i, j
    while a > 0 and sg[i]["s"] - sg[a - 1]["s"] <= 50: a -= 1
    while b < len(sg) - 1 and sg[b + 1]["e"] - sg[j]["e"] <= 50: b += 1
    fmt = lambda t: f"{int(t) // 60}:{int(t) % 60:02d}"
    lines = "\n".join(f"[{k}] ({fmt(sg[k]['s'])}) {sg[k]['text'][:260]}" for k in range(a, b + 1))
    res = llm.chat_json(
        "You cut short clips out of a longer video. You get numbered transcript lines and the current clip (from line X to line Y). "
        "Choose the best clip around the same moment: it must start where the thought or the question starts, and end when the point is finished "
        "(the answer, the punchline or the conclusion is in), so a viewer who has not seen the video understands it. Do not drift into another topic. "
        f"The clip must be between {int(minlen)} and {int(maxlen)} seconds. Reply ONLY with JSON: " + '{"from":number,"to":number}',
        f"Current clip: line {i} to line {j}.\n{lines}", max_tokens=500, role="rating")
    try: f, t = int(res["from"]), int(res["to"])
    except Exception: return None
    if not (a <= f <= t <= b): return None
    ns, ne = sg[f]["s"], sg[t]["e"]
    if not (minlen * 0.8 <= ne - ns <= maxlen + 2): return None
    if max(0.0, min(ne, c["e"]) - max(ns, c["s"])) < 0.5 * (c["e"] - c["s"]): return None          # a different moment: ignore
    return ns, ne

def snap_clip(s, e, words, segs, minlen, maxlen, duration, bounds=None):
    """Move a clip so it starts at the beginning of a thought (no filler, no half sentence) and ends when a sentence is finished.
    Only moves a little (start up to 3 s, end up to 4 s) and keeps the length allowed. Returns (start, end, changed)."""
    if not words: return s, e, False
    bounds = bounds if bounds is not None else _boundaries(words, segs)
    import bisect
    # start: the word that follows the closest finished sentence before (or just after) the current start
    starts = [0.0] + [b for b in bounds]
    cand = [b for b in starts if s - 3.0 <= b <= s + 2.0]
    ws = None
    if cand:
        b0 = min(cand, key=lambda b: abs(b - s))
        nxt = [w for w in words if w["s"] >= b0 - 0.05]
        ws = nxt[0]["s"] if nxt else None
    else:
        near = [w for w in words if s - 0.4 <= w["s"] <= s + 1.5]
        ws = near[0]["s"] if near else None
    ns = ws if ws is not None else s
    for w in words:                                   # skip filler words at the very start
        if w["s"] >= ns - 0.01:
            if w["w"].strip(" ,.!?؟…").lower() in _FILLER: ns = w["e"]
            else: break
    if ns >= e - minlen * 0.6: ns = s
    # end: the closest finished sentence after the current end (preferred), else just before it
    lo, hi = max(ns + minlen * 0.8, e - 3.0), min(ns + maxlen + 3.0, e + 8.0, duration)         # a sentence may need up to 8 s more to finish
    ok = [b for b in bounds if lo <= b <= hi]
    ne = min(ok, key=lambda b: (abs(b - e) + (0 if b >= e else 1.0))) if ok else e
    ne = min(ne, duration)
    return ns, ne, (abs(ns - s) > 0.05 or abs(ne - e) > 0.05)

def clean_edges(clips, words, segs=()):
    """Share of clips that start where a thought begins and end where a sentence finishes. Strict: end punctuation or a
    real pause only (speech-segment edges do not count). Clip times include the small padding, which is removed here."""
    import bisect
    bnd = _boundaries(words, [])                                   # ends of sentences or thoughts
    begin = sorted({words[0]["s"]} | {words[j + 1]["s"] for j, w in enumerate(words[:-1]) if any(abs(w["e"] - b) < 0.02 for b in bnd[bisect.bisect_left(bnd, w["e"] - 0.03): bisect.bisect_left(bnd, w["e"] + 0.03) + 1])})
    def near(arr, t, tol):
        i = bisect.bisect_left(arr, t); return any(abs(arr[j] - t) <= tol for j in (i - 1, i) if 0 <= j < len(arr))
    n = max(1, len(clips)); st = en = 0
    for s, e in clips:
        s0, e0 = s + 0.15, e - 0.35
        w0 = next((w for w in words if w["s"] >= s0 - 0.05), None)
        st += near(begin, s0, 0.15) and not (w0 and w0["w"].strip(" ,.!?").lower() in _FILLER)
        en += near(bnd, e0, 0.15)
    return st / n, en / n

def _title(c):
    t = c["text"].strip()
    if not t:
        return "Highlight"
    first = re.split(r"(?<=[.!?])\s", t)[0]
    return (first[:70] + "...") if len(first) > 72 else first

def _llm_rate_path_b(cands, mode, log, brief):
    from GameplayAutomation.tools import head_shorts_editor
    content_mode = brief.get("content_mode") or mode
    game = brief.get("game") or ("Delta Force" if content_mode == "solo_silent" else "Gameplay")
    video_path = brief.get("video_path")
    out = {}
    for i, c in enumerate(cands):
        start_s = float(c.get("start", c.get("s", 0.0)))
        end_s = float(c.get("end", c.get("e", start_s)))
        seg = [{"start": start_s, "end": end_s,
                "text": c.get("text", "")[:1500]}]
        frames = [str(c["visual"])] if c.get("visual") else None
        ev = head_shorts_editor.evaluate_candidate(
            mode=content_mode,
            game=game,
            transcript_segments=seg,
            frame_notes=frames,
            source_duration=brief.get("source_duration"),
            video_path=video_path,
            window_start=start_s if video_path else None,
            window_end=end_s if (video_path and end_s > start_s) else None,
            role="vision" if video_path else "rating",
        )
        if ev.get("status") != "ok":
            log(f"Head Shorts Editor {ev.get('status')} for candidate {i}: {ev.get('reason')}")
            continue
        res = ev["result"]
        score_100 = round(res["scores"]["overall_score"] * 10) if res["decision"] == "APPROVE" else min(
            49, round(res["scores"]["overall_score"] * 5)
        )
        out[i] = {
            "id": i,
            "score": score_100,
            "title": res.get("youtube_title") or "",
            "hashtags": res.get("hashtags") or [],
            "idea": res.get("top_hook_text") or "",
            "editorial": res,
        }
    return out


def _llm_rate(cands, mode, log, brief=None):
    if not settings.get()["features"]["llm_rating"]:
        return {}
    if not llm.model_id("rating"):
        log("No AI model connected: using audio + speech scoring only")
        return {}
    if brief and (brief.get("head_shorts_editor") is True or brief.get("content_mode") in {"coop_hindi", "solo_silent"}):
        return _llm_rate_path_b(cands, mode, log, brief)
    p = llm.provider("rating")
    log(f"Rating moments with {p['name']}...")
    items = [{"id": i, "text": c["text"][:500], **({"visual": c["visual"]} if c.get("visual") else {})} for i, c in enumerate(cands)]
    wants = ""
    if brief and brief.get("ideas"):
        wants += "The creator wants moments like:\n- " + "\n- ".join(brief["ideas"]) + "\nScore moments that match these much higher and set \"idea\" to the matching line (else \"\").\n"
    if brief and brief.get("prompt"):
        wants += "Creator's own description of what they want (follow its tone, audience and taste):\n" + brief["prompt"][:3000] + "\n"
    if brief and brief.get("avoid"):
        wants += "Score moments about these very low:\n- " + "\n- ".join(brief["avoid"]) + "\n"
    if brief and brief.get("notes"):
        wants += ("The creator commented on clips picked before. Avoid moments with the same problems and score them lower:\n- "
                  + "\n- ".join(brief["notes"]) + "\n")
    try:
        from . import insights; wants += insights.llm_hint(mode)
    except Exception: pass
    sysmsg = ("You pick viral short-video moments. Each candidate may include 'text' (spoken transcript, "
        "possibly Hindi/English/other) and 'visual' (what was detected on screen: kills, big damage, cutscenes, "
        "dialogue, laughter, or static menus). Rate 0-100 how well it works as a standalone short (real kills, "
        "big damage, story moments, funny banter/fails, clear payoff). Score static/menu/loading screens very low. "
        "Write titles and hashtags in the same "
        "language and script as the transcript (never mix in English letters unless the transcript does). " + wants + "Reply ONLY with a JSON "
        'array: [{"id":0,"score":0-100,"title":"max 8 words catchy title","hashtags":["#a","#b"],"idea":""}]')
    # small batches, each saved as soon as it is rated: a slow local model that times out loses one batch, not all,
    # and a retried job reuses every batch already rated instead of starting over
    import hashlib
    from .config import DATA
    cdir = DATA / "cache" / "rating"; cdir.mkdir(parents=True, exist_ok=True)
    out, failed, B = {}, 0, 10
    for b0 in range(0, len(items), B):
        part = items[b0:b0 + B]
        key = hashlib.sha1(json.dumps([llm.model_id("rating"), mode, sysmsg, part], ensure_ascii=False).encode()).hexdigest()[:20]
        f = cdir / f"{key}.json"; res = None
        if f.exists():
            try: res = json.loads(f.read_text("utf-8")) or None
            except Exception: res = None
        for attempt in range(2 if res is None else 0):
            try: res = llm.chat_json(sysmsg, f"Video type: {mode}\nCandidates:\n{json.dumps(part)}", role="rating")
            except Exception as e: res = None; log(f"AI rating batch {b0 // B + 1}: {type(e).__name__}")
            if isinstance(res, list):
                if res: f.write_text(json.dumps(res), "utf-8")         # an empty reply is not worth keeping
                break
        if not isinstance(res, list): failed += 1; continue
        out.update({int(r["id"]): r for r in res if isinstance(r, dict) and "id" in r})
    if failed: log(f"AI rating: {failed} of {(len(items) + B - 1) // B} batches got no usable reply; those moments use audio + speech scoring")
    if not out: log("LLM reply unusable: heuristic scoring only")
    return out
