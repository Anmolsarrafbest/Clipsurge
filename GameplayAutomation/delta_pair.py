"""Offline, two-session Delta Force edits. Feed cues are evidence, not exact kill totals."""
import json
import re
from pathlib import Path

import cv2

import game_presets
from clipsurge.workload import check_render_space, encode_video


def length(cuts):
    return sum(c["end"] - c["start"] for c in cuts)


def hud_reader():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return None
    reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)

    def read(path, second):
        frame = game_presets.read_sample(path, second)
        if frame is None:
            return ""
        crop = cv2.resize(frame[290:461, 337:623], None, fx=3, fy=3)
        rows, _ = reader(crop)
        return " ".join(text.lower() for _, text, confidence in rows or [] if confidence >= .72)
    return read


def score(cut, text):
    # Only reward HUD evidence attached to a player-side feed event.
    cues = cut["kill_cues"]
    bonus = 0
    label = "RAPID STREAK" if cues >= 3 else "BACK TO BACK"
    if re.search(r"overtime|hold the line|defen[ds]|last stand", text):
        label, bonus = "HOLD THE LINE", 28
    elif re.search(r"(?:multi|quadra|trip[lt]e).?kil", text):
        label, bonus = "MULTIKILL", 24
    elif re.search(r"long shot|headshot", text):
        label, bonus = "LONG SHOT" if "long shot" in text else "HEADSHOT", 14
    elif cues == 1:
        return None
    return dict(cut, label=label, weight=20 * min(cues, 7) + cut["fight_score"] * .45 + bonus)


def plan(sessions, read=None, *, weekly=False):
    pool = []
    for index, (path, duration, hits) in enumerate(sessions):
        fights = game_presets.delta_force_fights(hits, duration)
        for fight in fights[:18]:
            text = read(path, min(duration - .1, fight["last_cue"] + .75)) if read else ""
            cut = score(fight, text)
            if cut:
                pool.append(dict(cut, source=index))
    pool.sort(key=lambda c: -c["weight"])
    if not weekly and (len(sessions) != 2 or {c["source"] for c in pool} != {0, 1}):
        return None
    # Reserve the best stretch from each recording. Extend context only into free space.
    chosen = []
    best = {}
    for c in pool:
        best.setdefault(c["source"], c)
    for c in list(best.values()) + pool:
        if c in chosen or len(chosen) >= 18:
            continue
        if any(x["source"] == c["source"] and
               max(x["start"], c["start"]) < min(x["end"], c["end"]) + 2 for x in chosen):
            continue
        chosen.append(c)
    chosen.sort(key=lambda c: -c["weight"])
    expanded = []
    for c in chosen:
        same = [x for x in chosen if x["source"] == c["source"]]
        start = max(0, c["start"] - 1, *(x["end"] + 1 for x in same if x["end"] <= c["start"]))
        end = min(sessions[c["source"]][1], c["end"] + 1,
                  *(x["start"] - 1 for x in same if x["start"] >= c["end"]))
        if length(expanded) + end - start <= 270:
            expanded.append(dict(c, start=start, end=end))
    if length(expanded) < 90 or (not weekly and len({c["source"] for c in expanded}) != 2):
        return None
    finale = expanded[0]
    hook = next((c for c in expanded if c["source"] != finale["source"]), expanded[1])
    rest = [c for c in expanded if c not in (hook, finale)]
    full = [hook] + sorted(rest, key=lambda c: (c["source"], c["start"])) + [finale]
    teaser = [hook, finale]
    for c in rest:
        if length(teaser) >= 60:
            break
        if length(teaser + [c]) <= 69:
            teaser.insert(-1, c)
    # If the next whole fight would push past 69s, remove excess lead/tail
    # from that fight only, keeping every feed cue and its immediate aftermath.
    if length(teaser) < 60:
        for c in rest:
            if c in teaser:
                continue
            tight = dict(c, start=max(c["start"], c["first_cue"] - 1.5),
                         end=min(c["end"], c["last_cue"] + 1.5))
            if 60 <= length(teaser + [tight]) <= 69:
                teaser.insert(-1, tight)
                break
    if length(teaser) < 60:
        return None
    return full, teaser


def render(sessions, cuts, dest, vertical):
    """One sequential encode per output, using the project's GPU/CPU fallback."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    width, height = (1080, 1920) if vertical else (1920, 1080)
    args = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    filters, labels, pads = [], [], []
    total = 0
    for i, c in enumerate(cuts):
        path, _, _, audio = sessions[c["source"]]
        frames = round(60 * (c["end"] - c["start"]))
        duration = frames / 60
        args += ["-ss", str(c["start"]), "-t", str(duration + .1), "-threads", "2", "-i", str(path.resolve())]
        crop = ",crop=608:1080" if vertical else ""
        filters.append(f"[{i}:v:0]fps=60:start_time=0,trim=end_frame={frames},setpts=N/(60*TB),"
                       f"scale=1920:1080:flags=lanczos,setsar=1,format=yuv420p{crop}[v{i}]")
        sound = f"[{i}:a:0]aresample=48000,apad" if audio else "anullsrc=r=48000:cl=stereo"
        filters.append(f"{sound},aformat=channel_layouts=stereo,atrim=end_sample={frames*800},"
                       f"asetpts=N/SR/TB,afade=t=in:d=0.03,afade=t=out:st={duration-.06}:d=0.06[a{i}]")
        pads.append(f"[v{i}][a{i}]")
        start = total / 60
        total += frames
        message = "FINAL PUSH" if i == len(cuts)-1 else c["label"]
        labels.append((start, start + 2.2, f"{i+1:02}   /   {message}"))
    seconds = total / 60
    if vertical:
        labels.append((seconds-3, seconds, "FULL VIDEO   /   DOWN TO THE WIRE"))
    graphics = [f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: B,Segoe UI Black,55,&H0078FFA7,&H00FFFFFF,&H00140E09,&H90000000,-1,0,0,0,100,100,0,0,1,4,3,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""]
    def stamp(t):
        n = round(t * 100)
        return f"0:{n//6000:02}:{n//100%60:02}.{n%100:02}"

    for start, end, text in labels:
        x, y, anchor = (525, 482, 5) if vertical else (332, 828, 4)
        graphics.append(rf"Dialogue: 0,{stamp(start)},{stamp(end)},B,,0,0,0,,{{\an{anchor}\move({x-16},{y},{x},{y},0,160)\fad(40,180)}}{text}")
    (dest.parent / "titles.ass").write_text("\n".join(graphics)+"\n", encoding="utf-8")
    filters.append("".join(pads) + f"concat=n={len(cuts)}:v=1:a=1[video][audio]")
    filters.append(f"[video]scale={width}:{height}:flags=lanczos,setsar=1," +
                   f"ass=titles.ass,fade=t=out:st={seconds-.25}:d=0.25[v]")
    filters.append(f"[audio]afade=t=out:st={seconds-.3}:d=0.3,loudnorm=I=-14:TP=-1.7:LRA=10,aresample=48000[a]")
    encode_video(args + ["-filter_complex_threads", "4", "-filter_complex", ";".join(filters),
                         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "fast",
                         "-crf", "19", "-r", "60", "-pix_fmt", "yuv420p", "-c:a", "aac",
                         "-b:a", "192k", "-movflags", "+faststart", str(dest.resolve())],
                 cwd=dest.parent, stage="Delta Force highlights")

def build(sources, folder, info, scan, fingerprint, today, allow_upload, *, week=None):
    """Return ledger rows only after both exports pass validation."""
    sessions = []
    versions = []
    for path in sources:
        stat = path.stat()
        data = info(path)
        video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
        duration = float(data["format"]["duration"])
        if not video or video["width"] * 9 != video["height"] * 16 or duration < 60:
            if week:
                continue
            return {}
        versions.append([stat.st_size, stat.st_mtime_ns])
        audio = any(s["codec_type"] == "audio" for s in data["streams"])
        sessions.append((path, duration, scan(path), audio))
    sources = [s[0] for s in sessions]
    if not sources:
        return {}
    edits = plan([s[:3] for s in sessions], hud_reader(), weekly=bool(week))
    if not edits:
        return {}
    check_render_space(folder, sum(map(length, edits)), copies=2)
    hook = edits[0][0]["label"].title()
    title = f"Down to the Wire | {hook} and the Final Push | Delta Force {today}"
    if week:
        title = f"Down to the Wire | {hook} | Delta Force Weekly Highlights | Week of {week}"
    tags = ["Delta Force", "Delta Force gameplay", "Warfare", "The Crimson Blade"]
    full = folder / "full" / "Down-to-the-Wire.mp4"
    short = folder / "short" / "Score-Rush.mp4"
    for path, cuts, vertical in zip((full, short), edits, (False, True)):
        render(sessions, cuts, path, vertical)
        data = info(path)
        stream = next(s for s in data["streams"] if s["codec_type"] == "video")
        seconds = float(data["format"]["duration"])
        if (abs(seconds - length(cuts)) > .35 or
                (stream["width"], stream["height"]) != ((1080, 1920) if vertical else (1920, 1080))):
            raise RuntimeError("Delta pair export validation failed")
        meta = dict(game="Delta Force", sources=list(map(str, sources)), cuts=cuts,
                    length=seconds, tags=tags, mode="kill-montage", full_title=title)
        if vertical:
            meta.update(title=f"{cuts[0]['label'].title()} to the Final Push | Delta Force #Shorts",
                        manual_short=True, description=f"Watch the full edit on The Crimson Blade: {title}",
                        crop_mode="centered-9:16", first_hit_offset=cuts[0]["first_cue"]-cuts[0]["start"])
        else:
            chapters = []
            for i, c in enumerate(cuts):
                t = int(length(cuts[:i]))
                if not chapters or (t - chapters[-1][0] >= 15 and seconds-t >= 10):
                    chapters.append((t, c["label"].title()))
            times = "\n".join(f"{t//60}:{t%60:02} {label}" for t, label in chapters)
            intro = f"Delta Force week of {week}" if week else "Two Delta Force sessions"
            meta.update(title=title, full_description=f"{intro}, {len(cuts)} fights. "
                        f"Watch for the final push.\n\n{times}\n\n#DeltaForce #Gaming",
                        full_thumbnail_timestamp=length(cuts[:-1])+cuts[-1]["first_cue"]-cuts[-1]["start"])
        (path.parent / "source.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    base = dict(game="Delta Force", date=today, never_upload=not allow_upload)
    rows = {}
    for path, version in zip(sources, versions):
        stat = path.stat()
        if version != [stat.st_size, stat.st_mtime_ns]:
            raise RuntimeError("Recording changed during pair render")
        if week:
            continue  # Daily Shorts retain their own ledger rows.
        rows[str(path).casefold()] = dict(base, version=version, fingerprint=fingerprint(path),
            source_path=str(path), status="included-in-pair", full_upload_attempt="skip",
            video_type="pair_source")
    key = str(full).casefold()
    stat = full.stat()
    version = [stat.st_size, stat.st_mtime_ns]
    fp = fingerprint(full)
    base.update(version=version, source_path=str(full), pair_priority=True,
                pair_sources=[str(p) for p in sources])
    rows[key] = dict(base, reel=str(full), video_type="long_form_highlight", fingerprint=fp,
                     status="long_form_pending", full_title=title,
                     full_gameplay_export=dict(path=str(full), version=version, fingerprint=fp))
    rows[str(short).casefold()] = dict(base, reel=str(short), video_type="short", recording_key=key,
        status="awaiting-upload", require_full_link=True, reel_fingerprint=fingerprint(short))
    return rows
