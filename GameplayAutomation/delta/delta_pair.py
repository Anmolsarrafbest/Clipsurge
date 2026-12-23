"""Offline, two-session Delta Force edits. Feed cues are evidence, not exact kill totals."""
import json
import random
import re
from tempfile import TemporaryDirectory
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


def session_cuts(hits, duration):
    """Keep the lead-up and aftermath of distinct fights, with a fast opening."""
    fights = game_presets.delta_force_fights(hits, duration)
    chosen = []
    for f in fights:
        start = max(0, f["first_cue"] - (1 if not chosen else 9))
        end = min(duration, f["last_cue"] + 5)
        for other in chosen:
            if other["last_cue"] < f["first_cue"]:
                start = max(start, other["end"])
            else:
                end = min(end, other["start"])
        if start > f["first_cue"] - .5 or end < f["last_cue"] + 1:
            continue
        chosen.append(dict(f, start=start, end=end, source=0,
                           label="RAPID STREAK" if f["kill_cues"] >= 3 else ""))
        if length(chosen) >= 660:
            break
    if length(chosen) < 601 or length(chosen) >= duration - 1:
        return []
    return chosen[:1] + sorted(chosen[2:], key=lambda c: c["start"]) + chosen[1:2]


def render_long(sessions, cuts, dest):
    """Bound simultaneous decoders for long edits and join without re-encoding."""
    check_render_space(dest, length(cuts), copies=2)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        segments = []
        for i in range(0, len(cuts), 6):
            part = work / f"part-{i}.mp4"
            render(sessions, cuts[i:i+6], part, False, standalone=True)
            segments.append(f"file '{part.name}'")
        (work / "parts.txt").write_text("\n".join(segments), encoding="ascii")
        encode_video(["ffmpeg", "-v", "error", "-nostdin", "-f", "concat", "-i", "parts.txt",
                      "-c", "copy", "-movflags", "+faststart", "edit.mp4"], cwd=work,
                     stage="Joining Delta Force highlights")
        (work / "edit.mp4").replace(dest)


def session_edit(source, entry, dest, info):
    cuts = session_cuts(entry["hits"], entry["duration"])
    if not cuts:
        return None
    render_long([(source, entry["duration"], [], bool(entry["audio"]))], cuts, dest)
    data = info(dest)
    seconds = float(data["format"]["duration"])
    if (abs(seconds - length(cuts)) > 2 or not 600 <= seconds <= 900
            or not any(s.get("width") == 1920 and s.get("height") == 1080 for s in data["streams"])
            or entry["audio"] and not any(s["codec_type"] == "audio" for s in data["streams"])):
        raise ValueError("Session edit failed validation")
    meta = dict(game="Delta Force", source=str(source), cuts=cuts, length=seconds,
                full_title="Under Fire | Delta Force Battle Highlights",
                full_thumbnail_timestamp=cuts[0]["first_cue"] - cuts[0]["start"],
                full_description=f"{len(cuts)} fights from one Delta Force session. #DeltaForce #Gaming")
    (dest.parent / "source.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return dest


def _expand_weekly_top_n(chosen, sessions, bounds=None, *,
                         natural_lead=15.0, natural_tail=10.0,
                         max_total_seconds=720.0, min_gap=0.5):
    """Keep each Top-N fight's natural action context without forcing dead-air padding."""
    if not chosen:
        return []
    bounds = bounds or {}
    items = []
    for c in chosen:
        src = c["source"]
        duration = sessions[src][1]
        lo, hi = bounds.get(src, {}).get(c["rank"], (0.0, duration))
        lo = max(0.0, float(lo))
        hi = min(float(duration), float(hi))
        # Start from the fight core, then expand only up to natural lead/tail context.
        core_start = max(lo, min(float(c["start"]), float(c["first_cue"])))
        core_end = min(hi, max(float(c["end"]), float(c["last_cue"])))
        want_lo = max(lo, core_start - float(natural_lead))
        want_hi = min(hi, core_end + float(natural_tail))
        items.append(dict(c, start=want_lo, end=want_hi, _core_start=core_start, _core_end=core_end))

    # Resolve any overlap between neighboring chosen moments cleanly at the midpoint.
    by_source = {}
    for item in items:
        by_source.setdefault(item["source"], []).append(item)
    for group in by_source.values():
        group.sort(key=lambda x: x["_core_start"])
        for left, right in zip(group, group[1:]):
            if left["end"] + min_gap > right["start"]:
                mid = (left["_core_end"] + right["_core_start"]) / 2.0
                left["end"] = max(left["_core_end"], min(left["end"], mid - min_gap / 2.0))
                right["start"] = min(right["_core_start"], max(right["start"], mid + min_gap / 2.0))

    # Soft ceiling only (ideal ~10m; trim excess outer padding from lowest-ranked clips if above max_total_seconds).
    total = sum(x["end"] - x["start"] for x in items)
    if total > max_total_seconds:
        excess = total - max_total_seconds
        for item in reversed(items):
            if excess <= 0:
                break
            trim_lead = min(max(0.0, item["_core_start"] - item["start"]), excess)
            item["start"] += trim_lead
            excess -= trim_lead
            if excess <= 0:
                break
            trim_tail = min(max(0.0, item["end"] - item["_core_end"]), excess)
            item["end"] -= trim_tail
            excess -= trim_tail

    return [{k: v for k, v in x.items() if not k.startswith("_")} for x in items]


def _tight_teaser_cut(cut):
    """Trim a ~60s Top-10 moment down to its core action for the 60-69s vertical teaser."""
    return dict(
        cut,
        start=max(cut["start"], cut["first_cue"] - 2.5),
        end=min(cut["end"], cut["last_cue"] + 2.0),
    )


def plan(sessions, read=None, *, weekly=False, extended=False, bounds=None,
         top_n=10, target_seconds=600.0):
    pool = []
    for index, (path, duration, hits) in enumerate(sessions):
        fights = game_presets.delta_force_fights(hits, duration)
        for fight in (fights if extended else fights[:18]):
            text = read(path, min(duration - .1, fight["last_cue"] + .75)) if read and fight["rank"] <= 18 else ""
            cut = score(fight, text)
            if not cut and extended:
                cut = dict(fight, label="ON TARGET", weight=fight["fight_score"] * .45)
            if cut:
                pool.append(dict(cut, source=index))
    pool.sort(key=lambda c: -c["weight"])
    if not weekly and (len(sessions) != 2 or {c["source"] for c in pool} != {0, 1}):
        return None
    if weekly and extended:
        # Start with the best moments, then add distinct fights until the edit is long enough.
        chosen = []
        best = {}
        for c in pool:
            best.setdefault(c["source"], c)

        def pick(candidates, min_spacing, limit):
            for c in candidates:
                if len(chosen) >= limit:
                    break
                if c in chosen:
                    continue
                if any(
                    x["source"] == c["source"]
                    and (
                        max(x["start"], c["start"]) < min(x["end"], c["end"]) + 2
                        or abs(x["first_cue"] - c["first_cue"]) < min_spacing
                    )
                    for x in chosen
                ):
                    continue
                chosen.append(c)

        pick(list(best.values()) + pool, 30.0, int(top_n))
        if len(chosen) < int(top_n):
            pick(pool, 0.0, int(top_n))
        chosen.sort(key=lambda c: -c["weight"])
        expanded = _expand_weekly_top_n(chosen, sessions, bounds=bounds)
        target = min(720, max(601, target_seconds))
        for spacing in (30.0, 0.0):
            while length(expanded) < target:
                before = len(chosen)
                pick(pool, spacing, before + 1)
                if len(chosen) == before:
                    break
                chosen.sort(key=lambda c: -c["weight"])
                expanded = _expand_weekly_top_n(chosen, sessions, bounds=bounds)
        if not 600 <= length(expanded) <= 900:
            return None
        finale = expanded[0]
        hook = next((c for c in expanded if c["source"] != finale["source"]), expanded[1] if len(expanded) > 1 else finale)
        rest = [c for c in expanded if c not in (hook, finale)]
        full = ([hook] + sorted(rest, key=lambda c: (c["source"], c["start"])) + [finale]
                if hook is not finale else [finale])
        # Build a tight vertical teaser (up to 69s) strictly inside the chosen Top-N windows.
        tight_hook = _tight_teaser_cut(hook)
        tight_finale = _tight_teaser_cut(finale)
        teaser = [tight_hook, tight_finale] if hook is not finale else [tight_finale]
        for c in rest:
            if length(teaser) >= 60:
                break
            tight = _tight_teaser_cut(c)
            if length(teaser + [tight]) <= 69:
                teaser.insert(-1, tight)
        if length(teaser) < 60:
            for c in rest:
                tight = _tight_teaser_cut(c)
                if any(t["source"] == c["source"] and t["rank"] == c["rank"] for t in teaser):
                    continue
                need = 60.5 - length(teaser)
                extra_end = min(c["end"], tight["end"] + max(0.0, need))
                grown = dict(tight, end=extra_end)
                if 60 <= length(teaser + [grown]) <= 69:
                    teaser.insert(-1, grown)
                    break
        if length(teaser) < 10 or length(teaser) > 69:
            return None
        return full, teaser
    # Reserve the best stretch from each recording. Extend context only into free space.
    chosen = []
    best = {}
    for c in pool:
        best.setdefault(c["source"], c)
    for c in list(best.values()) + pool:
        if c in chosen or (not extended and len(chosen) >= 18):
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
        if length(expanded) + end - start <= (720 if extended else 270):
            expanded.append(dict(c, start=start, end=end))
        if extended and length(expanded) >= 660:
            break
    if length(expanded) < (601 if extended else 90) or (not weekly and len({c["source"] for c in expanded}) != 2):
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


def render(sessions, cuts, dest, vertical, *, standalone=False):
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
        video = (f"[{i}:v:0]fps=60:start_time=0,trim=end_frame={frames},setpts=N/(60*TB),"
                 "scale=1920:1080:flags=lanczos,setsar=1,format=yuv420p")
        if standalone and vertical and c.get("wide"):
            # Preserve side targets in third-person vehicle fights.
            filters.extend([video + f",split[play{i}][back{i}]",
                            f"[back{i}]crop=608:1080,scale=152:270,boxblur=8:2,"
                            f"eq=brightness=-0.22,scale=608:1080[bg{i}]",
                            f"[play{i}]crop=1200:1080,scale=608:548[wide{i}]",
                            f"[bg{i}][wide{i}]overlay=0:266[v{i}]"])
        elif standalone and vertical and c.get("show_health"):
            # The 9:16 crop removes the player's lower-left health indicator.
            filters.extend([video + f",split[play{i}][hud{i}]",
                            f"[play{i}]{crop[1:]}[center{i}]",
                            f"[hud{i}]crop=336:70:20:960,pad=340:74:2:2:color=black[hp{i}]",
                            f"[center{i}][hp{i}]overlay=32:902[v{i}]"])
        else:
            filters.append(video + crop + f"[v{i}]")
        sound = f"[{i}:a:0]aresample=48000,apad" if audio else "anullsrc=r=48000:cl=stereo"
        filters.append(f"{sound},aformat=channel_layouts=stereo,atrim=end_sample={frames*800},"
                       f"asetpts=N/SR/TB,afade=t=in:d=0.03,afade=t=out:st={duration-.06}:d=0.06[a{i}]")
        pads.append(f"[v{i}][a{i}]")
        start = total / 60
        total += frames
        if standalone:
            if c.get("label"):
                labels.append((start, start + min(duration, 1.8), c["label"]))
        else:
            message = "FINAL PUSH" if i == len(cuts)-1 else c["label"]
            labels.append((start, start + 2.2, f"{i+1:02}   /   {message}"))
    seconds = total / 60
    if vertical and not standalone:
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
        x, y, anchor = (525, 350 if standalone and cuts[0].get("wide") else 482, 5) if vertical else (332, 828, 4)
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

def moment_title(cuts, used_titles=()):
    templates = json.loads(Path(__file__).with_name("moment_titles.json").read_text(encoding="utf-8"))
    hook = cuts[0]["label"].title()
    titles = [template.format(count=len(cuts), hook=hook) for template in templates]
    used = [title.casefold() for title in used_titles]
    seen = set(used)

    def opening(title):
        return re.sub(r"\d+", "#", title.partition("|")[0].casefold())

    recent = {opening(title) for title in used[-8:]}
    unused = [title for title in titles if title.casefold() not in seen]
    fresh = [title for title in unused if opening(title) not in recent]
    return random.choice(fresh or unused or [t for t in titles if opening(t) not in recent] or titles)


def previous_titles(state):
    return [row["full_title"] for row in state.values()
            if isinstance(row, dict) and row.get("pair_priority") and row.get("full_title")]


def build(sources, folder, info, scan, fingerprint, today, allow_upload, *, week=None, saved=None,
          used_titles=()):
    """Return ledger rows only after both exports pass validation."""
    sessions = []
    versions = []
    saved = saved or {}
    for path in sources:
        if week and path in saved:
            entry = saved[path]
            sessions.append((path, entry["duration"], entry["hits"], bool(entry["audio"])))
            continue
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
    reader = hud_reader()

    def read_hud(path, second):
        if path in saved:
            clip = next(c for c in saved[path]["clips"] if c["start"] <= second <= c["end"])
            return reader(clip["path"], second - clip["start"])
        return reader(path, second)

    bounds = {}
    for idx, (path, _, _, _) in enumerate(sessions):
        if path in saved:
            bounds[idx] = {c["fight"]["rank"]: (c["start"], c["end"]) for c in saved[path]["clips"]}

    edits = plan([s[:3] for s in sessions], read_hud if reader else None,
                 weekly=bool(week), extended=True, bounds=bounds if week else None)
    if not edits:
        return {}
    check_render_space(folder, sum(map(length, edits)), copies=2)
    title = moment_title(edits[0], used_titles)
    tags = ["Delta Force", "Delta Force gameplay", "Warfare"]
    full = folder / "full" / "Down-to-the-Wire.mp4"
    game_root = folder.parent.parent.parent if folder.parent.parent.name == "Long Videos" else None
    short = ((game_root / "Shorts" / today / folder.name) if game_root
             else (folder / "short")) / "Score-Rush.mp4"
    for path, cuts, vertical in zip((full, short), edits, (False, True)):
        # Rank on the original timeline, then seek relative to each saved fight.
        inputs = list(sessions)
        local_cuts = []
        for cut in cuts:
            original = sessions[cut["source"]][0]
            if original not in saved:
                local_cuts.append(cut)
                continue
            clip = next(c for c in saved[original]["clips"] if c["fight"]["rank"] == cut["rank"])
            if cut["start"] < clip["start"] or cut["end"] > clip["end"]:
                raise ValueError("Weekly cut outside saved fight")
            local_cuts.append(dict(cut, source=len(inputs), start=cut["start"] - clip["start"],
                                   end=cut["end"] - clip["start"]))
            inputs.append((clip["path"], clip["end"] - clip["start"], [], bool(saved[original]["audio"])))
        if vertical:
            render(inputs, local_cuts, path, vertical)
        else:
            render_long(inputs, local_cuts, path)
        data = info(path)
        stream = next(s for s in data["streams"] if s["codec_type"] == "video")
        seconds = float(data["format"]["duration"])
        if (abs(seconds - length(cuts)) > (.35 if vertical else 2) or
                (not vertical and not 600 <= seconds <= 900) or
                (stream["width"], stream["height"]) != ((1080, 1920) if vertical else (1920, 1080))):
            raise RuntimeError("Delta pair export validation failed")
        meta = dict(game="Delta Force", sources=list(map(str, sources)), cuts=cuts,
                    length=seconds, tags=tags, mode="kill-montage", full_title=title)
        if vertical:
            meta.update(title=f"{cuts[0]['label'].title()} to the Final Push | Delta Force #Shorts",
                        manual_short=True, description=f"Watch the full edit: {title}",
                        crop_mode="centered-9:16", first_hit_offset=cuts[0]["first_cue"]-cuts[0]["start"])
        else:
            chapters = []
            for i, c in enumerate(cuts):
                t = int(length(cuts[:i]))
                if not chapters or (t - chapters[-1][0] >= 15 and seconds-t >= 10):
                    chapters.append((t, c["label"].title()))
            times = "\n".join(f"{t//60}:{t%60:02} {label}" for t, label in chapters)
            meta.update(title=title, exact_full_title=True, full_description=f"{len(cuts)} fights in Delta Force. "
                        f"Which play would you replay?\n\n{times}\n\n#DeltaForce #Gaming",
                        full_thumbnail_timestamp=length(cuts[:-1])+cuts[-1]["first_cue"]-cuts[-1]["start"])
        (path.parent / "source.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    base = dict(game="Delta Force", date=today, never_upload=not allow_upload)
    rows = {}
    for path, version in zip(sources, versions) if not week else ():
        stat = path.stat()
        if version != [stat.st_size, stat.st_mtime_ns]:
            raise RuntimeError("Recording changed during pair render")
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
    if week:
        rows[key]["delta_week"] = week
        rows[key]["saved_sessions"] = sorted({saved[sources[c["source"]]]["fp"] for c in edits[0]
                                               if sources[c["source"]] in saved})
    rows[str(short).casefold()] = dict(base, reel=str(short), video_type="short", recording_key=key,
        status="awaiting-upload", require_full_link=True, reel_fingerprint=fingerprint(short))
    return rows
