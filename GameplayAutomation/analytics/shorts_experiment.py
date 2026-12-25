"""Plan distinct, matched Shorts, then feed a limited batch to the nightly uploader."""
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import game_presets as presets
from analytics_feedback import write_json
from shorts_inventory import TRIAL, cached, duplicate, read, reference_hashes, sidecar, signatures


def scan(app, source, key, cache, prior):
    path = Path(source["path"])
    game, duration = source["game"], source["duration"]
    if game == "Delta Force":
        kills = cached(cache / (key + ".kills.json"), lambda: prior.get("weekly_hits")
                       or app.detect(path, app.load_feed_templates(app.ROOT.parent / "AutoHighlights")))
        return {"kills": kills, "fights": presets.delta_force_fights(kills, duration)}

    def motion():
        activity = []
        peaks = app.general_candidates(path, source["audio"], game, activity=activity, limit=120)
        return dict(peaks=peaks, activity=activity)

    data = cached(cache / (key + ".motion.json"), motion)
    peaks = data["peaks"]
    if game == "Genshin Impact":
        damage, story = presets.optional_ocr(presets.genshin_cues, path, duration, peaks, ([], []))
        events = [dict(row, category="combat") for row in damage]
        events.extend(dict(row, category="story") for row in story)
    elif game == "Fortnite":
        events = presets.optional_ocr(presets.fortnite_eliminations, path, duration, peaks, [])
    else:
        events = presets.optional_ocr(presets.world_war_z_results, path, duration, peaks, [])
    data["events"] = events
    return data


def ranges(inventory, state):
    used = defaultdict(list)
    for row in state.values():
        if not isinstance(row, dict) or not row.get("reel") or row.get("video_type") == "long_form_highlight":
            continue
        data = sidecar(Path(row["reel"]))
        original = data.get("source") or row.get("source_path")
        for source in inventory["sources"].values():
            name = source["original"]
            if not (original and Path(original) == Path(name)):
                # Older manual edits store only relative times and a game.
                if data.get("source") or not data.get("manual_short") or row.get("game") != source["game"]:
                    continue
            for part in data.get("cuts") or [data]:
                if isinstance(part, dict) and isinstance(part.get("start"), (float, int)):
                    start = part["start"]
                    end = part.get("end") or start + (part.get("length") or 0)
                    used[name].append((start, end))
    return used


def overlaps(source, cuts, used):
    return any(cut["start"] + source["offset"] < right and cut["end"] + source["offset"] > left
               for cut in cuts for left, right in used[source["original"]])


def continuous(source, data):
    """Score both possible durations before reserving footage for a pair."""
    activity = data["activity"]
    candidates = []
    for event in data["events"] + data["peaks"]:
        if (source.get("game") == "Genshin Impact" and "observed" in event
                and not presets.qualifying_hit(event)):
            continue
        cue = event["time"]
        kind = event.get("category", "combat")
        if event.get("kind") == "victory" or "reason" in event and source["game"] == "World War Z":
            kind = "result"
        for group, lead, length in (("A", 12, 61), ("B", .5, 22)):
            start = max(0, cue - lead)
            end = min(start + length, source["duration"] - .1)
            if end - start < (60.1 if group == "A" else 18.1):
                continue
            segment = activity[int(start * 2):int(end * 2)]
            if not segment:
                continue
            density = sum(segment) / len(segment)
            if density < (.08 if kind == "story" else .16):
                continue
            if group == "B":
                if max(segment[:2]) < .3:
                    continue
                # End on a strong beat and reject extended still or menu sections.
                tail = max(range(35, len(segment)), key=segment.__getitem__)
                if segment[tail] < .3 or any(max(segment[i:i+6]) < .06 for i in range(tail - 5)):
                    continue
                end = min(end, start + (tail + 2) / 2)
            evidence = 2 if event.get("verified") else int(event in data["events"])
            score = evidence + density + min(1, event.get("confidence", 0)) * .3
            candidates.append(dict(group=group, category=kind, score=score,
                                   damage=event.get("observed") if event.get("verified") else None,
                                   cuts=[dict(start=start, end=end, first_cue=cue)]))
    return sorted(candidates, key=lambda item: -item["score"])


def delta_options(source, data, used):
    fights = [f for f in data["fights"] if not overlaps(source, [f], used)]
    options = []
    for group in ("A", "B"):
        remaining = list(fights)
        while remaining:
            cuts, length = [], 0
            for fight in remaining.copy():
                start = fight["start"] if group == "A" else max(0, fight["first_cue"] - .5)
                end = fight["end"] if group == "A" else min(fight["end"], fight["last_cue"] + 1.5)
                if length + end - start > (130 if group == "A" else 24.7):
                    continue
                cuts.append(dict(fight, start=start, end=end))
                remaining.remove(fight)
                length += end - start
                if length >= (60.2 if group == "A" else 18.2):
                    break
            if length < (60.2 if group == "A" else 18.2):
                break
            if group == "A":
                cuts = cuts[1:2] + sorted(cuts[2:], key=lambda c: c["start"]) + cuts[:1]
            options.append(dict(group=group, category="fight", cuts=cuts,
                                score=sum(c["fight_score"] for c in cuts) / len(cuts)))
    return options


def plan(app, inventory, cache, state, target=10):
    used = ranges(inventory, state)
    prior = {row.get("fingerprint"): row for row in state.values() if isinstance(row, dict)}
    choices = defaultdict(list)
    counts = {}
    for fp, source in inventory["sources"].items():
        path = Path(source["path"])
        if not path.is_file() or app.file_fingerprint(path) != fp:
            print(f"Skipping missing or replaced footage: {path.name}", flush=True)
            continue
        key = fp.split(":")[1]
        data = cached(cache / (key + ".scan.json"), lambda: scan(app, source, key, cache, prior.get(fp, {})))
        options = delta_options(source, data, used) if "fights" in data else continuous(source, data)
        counts[fp] = len(data.get("fights", data.get("peaks", [])))
        for option in options:
            choices[source["game"]].append(dict(option, fp=fp, game=source["game"]))
    history = reference_hashes(app, inventory, cache)
    pairs = []
    rejected = set()

    def select(options, group, category=None):
        for item in options:
            if item["group"] != group or category and item["category"] != category:
                continue
            source = inventory["sources"][item["fp"]]
            if overlaps(source, item["cuts"], used):
                continue
            frames = []
            for cut in item["cuts"]:
                key = f"{item['fp'].split(':')[1]}-{cut['start']:.3f}-{cut['end']:.3f}"
                if key in rejected:
                    break
                sample = cached(cache / "frames" / (key + ".json"),
                                lambda: signatures(source["path"], cut["start"], cut["end"] - cut["start"]))
                if not sample or duplicate(sample, history):
                    rejected.add(key)
                    break
                frames.extend(sample)
            else:
                for cut in item["cuts"]:
                    used[source["original"]].append((source["offset"] + cut["start"], source["offset"] + cut["end"]))
                history.extend(frames)
                return item
        return None

    while len(pairs) < target:
        before = len(pairs)
        for game, options in choices.items():
            options.sort(key=lambda item: -item["score"])
            # Alternate which edit gets first choice of the strongest moments.
            first = "B" if sum(pair[0]["game"] == game for pair in pairs) % 2 else "A"
            available = {o["category"] for o in options
                         if o["group"] != first and not overlaps(inventory["sources"][o["fp"]], o["cuts"], used)}
            while available:
                lead = select([o for o in options if o["category"] in available], first)
                if not lead:
                    break
                other = select(options, "A" if first == "B" else "B", lead["category"])
                if other:
                    pairs.append([lead, other])
                    break
                available.remove(lead["category"])
            if len(pairs) >= target:
                break
        if len(pairs) == before:
            break
    assignments = []
    for i, pair in enumerate(pairs, 1):
        for item in pair:
            item["pair"] = i
            item["slot"] = f"{TRIAL}-{i:02d}-{item['group']}"
            assignments.append(item)
    return dict(assignments=assignments, detected=counts, duplicate_segments=len(rejected))


def low_damage(item):
    return (item.get("game") == "Genshin Impact" and item.get("damage") is not None
            and item["damage"] < presets.MIN_TITLE_DAMAGE)


def render(app, source, item, folder):
    if sum(c["end"]-c["start"] for c in item["cuts"])>18:
        raise ValueError("Legacy retention experiment retired")
    if low_damage(item):
        raise ValueError("Genshin damage Shorts require a verified hit above 400,000")
    path = Path(source["path"])
    if app.file_fingerprint(path) != item["fp"]:
        raise ValueError("Inventory recording changed")
    cuts = item["cuts"]
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / "gameplay-reel.mp4"
    with TemporaryDirectory(dir=folder) as temp:
        work = Path(temp) / final.name
        if len(cuts) == 1:
            presets.render(path, work, cuts[0]["start"], cuts[0]["end"] - cuts[0]["start"])
        else:
            presets.render_delta_force(path, work, cuts)
        info = app.media_info(work)
        length = float(info["format"]["duration"])
        low, high = (60, 130) if item["group"] == "A" else (18, 25)
        if not low <= length <= high or not any(s.get("width") == 1080 and s.get("height") == 1920
                                                for s in info["streams"]):
            raise ValueError("Invalid experimental Short format")
        if source["audio"] and not any(s["codec_type"] == "audio" for s in info["streams"]):
            raise ValueError("Missing gameplay audio")
        work.replace(final)
    mode = {"fight": "kill-montage", "combat": "combat-burst",
            "story": "story-or-event", "result": "mission-result"}[item["category"]]
    if item["category"] == "fight":
        title = f"{sum(c['kill_cues'] for c in cuts)} Eliminations | Delta Force"
    elif item.get("damage") and item["damage"] >= presets.MIN_TITLE_DAMAGE:
        title = f"{item['damage']:,} Damage in One Hit | Genshin Impact"
    elif item["game"] == "Genshin Impact":
        title = presets.short_title(path, mode, item["pair"])
    else:
        title = item["game"] + (" Final Moments" if item["category"] == "result" else " Battle Highlights")
    cue = cuts[0]["first_cue"]
    metadata = dict(source=str(path), game=item["game"], title=title, mode=mode, length=length,
                    start=cuts[0]["start"], cuts=cuts, experiment=TRIAL, group=item["group"], pair=item["pair"],
                    **app.cut_metadata(cuts[0]["start"], cue=cue, payoff=cue))
    write_json(folder / "source.json", metadata)
    return final, metadata


def prepare(app, inventory, cache, state):
    manifest = cache / "plan.json"
    if manifest.exists():
        return read(manifest)
    result = plan(app, inventory, cache, state)
    write_json(manifest, result)
    return result


def allowed(source, fp, exclusions, blocked):
    return (fp not in blocked and not any(str(Path(source[field]).resolve()).casefold() in exclusions
                                          for field in ("path", "original")))


def enroll(app, inventory, result, state, state_file, output, today, weekly, exclusions, blocked):
    """Persist selected slots before encoding so restart and retry use the same footage."""
    assignments = result["assignments"]
    sources = inventory["sources"]
    meta = state["_meta"]
    parents = {row.get("fingerprint"): key for key, row in state.items() if isinstance(row, dict)}
    for fp, source in sources.items():
        if fp not in result["detected"]:
            continue
        if fp in parents or not allowed(source, fp, exclusions, blocked):
            continue
        path = Path(source["path"])
        if not path.exists() or app.file_fingerprint(path) != fp:
            continue
        identity = str(path.resolve()).casefold()
        if identity in state:
            identity += "#" + fp
        record = dict(game=source["game"], source_path=str(path), fingerprint=fp, version=source["version"],
                      video_type="gameplay_recording", date=today, status="experiment-source", reel=None)
        if source["path"] != source["original"] or (weekly and source["game"] == "Delta Force"):
            record["full_upload_attempt"] = "skip"
        if source["game"] == "Delta Force":
            record["weekly_hits"] = read(state_file.parent / TRIAL / (fp.split(":")[1] + ".scan.json"))["kills"]
        state[identity] = record
        parents[fp] = identity
    meta["shorts_experiment"] = TRIAL
    app.save_state(state_file, state)

    pending = sum(row.get("experiment") == TRIAL and row.get("status") in {"awaiting-upload", "upload-started"}
                  and allowed(sources[row["source_fp"]], row["source_fp"], exclusions, blocked)
                  for row in state.values() if isinstance(row, dict) and row.get("source_fp") in sources)
    for item in assignments:
        if pending >= 2:
            break
        if low_damage(item):
            continue
        slot, fp = item["slot"], item["fp"]
        source = sources[fp]
        if slot in state or fp not in parents or not allowed(source, fp, exclusions, blocked):
            continue
        parent = state[parents[fp]]
        path = Path(source["path"])
        if parent.get("never_upload") or not path.exists() or app.file_fingerprint(path) != fp:
            continue
        with app.media_worker():
            final, data = render(app, source, item, output / app.basename(source["game"])
                                 / "Shorts" / today / TRIAL / slot)
        state[slot] = dict(experiment=TRIAL, group=item["group"], pair=item["pair"],
                           category=item["category"], cuts=item["cuts"], game=item["game"],
                           recording_key=parents[fp], version=parent.get("version"),
                           source_path=source["path"], original=source["original"], source_fp=fp,
                           reel=str(final), reel_fingerprint=app.reel_digest(final),
                           status="awaiting-upload", date=today, video_type="short",
                           preset=data["mode"], length=data["length"], title=data["title"],
                           lead_seconds=data["lead_seconds"], payoff_offset=data["payoff_offset"],
                           crop_mode=data["crop_mode"])
        app.save_state(state_file, state)
        pending += 1
        print(f"Queued {slot}: {data['title']}", flush=True)
