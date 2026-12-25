"""Local presets for Delta Force, Fortnite, and Genshin Impact."""
import hashlib
import re
import subprocess
from pathlib import Path
from math import ceil, sqrt

import cv2
import numpy as np

from clipsurge.video_gpu import open_capture, run_video
from clipsurge.game_signals import (
    GENSHIN_CHALLENGES, GENSHIN_CHALLENGE_HUD, PLAYER_DEFEAT,
    classify_genshin_challenge, game_result, is_menu, visible_text,
)


MIN_SECONDS = 10
MAX_SECONDS = 18
DELTA_MIN_SECONDS = 10
DELTA_MAX_SECONDS = 16
MIN_TITLE_DAMAGE = 400_001
GENSHIN_SHORT_LIMIT = 119
DELTA_MAX_REELS = 5

DELTA_TITLES = (
    "Delta Force Kill Compilation", "Delta Force Top Moments",
    "Delta Force Firefights", "Delta Force Kill Streaks",
    "Delta Force Combat Moments", "Delta Force Eliminations",
    "Delta Force Frontline Action", "Delta Force Best Fights",
    "Delta Force In the Heat of Battle", "Delta Force Kills and Close Calls",
)
GENSHIN_TITLES = {
    "domain-farming": (
        "Genshin Impact Domain Farming Run",
        "Farming Materials in Genshin Impact Domains",
        "Genshin Impact Domain Material Grind",
        "Running Domains for Materials | Genshin Impact",
    ),
    "big-damage": (
        "Genshin Impact Big Damage Moments", "Genshin Impact Damage Showcase",
        "Genshin Impact Best Hits",
    ),
    "verified-damage": ("Genshin Impact Big Damage Moment",),
    "quest-complete": ("Genshin Impact Quest and Challenge Highlights",),
    "story-or-event": (
        "Genshin Impact Story Moments", "Genshin Impact Story and Lore",
        "Genshin Impact Quest Highlights", "Genshin Impact Event and Story Scenes",
    ),
    "combat-burst": (
        "Genshin Impact Combat Showcase", "Genshin Impact Fight Highlights",
        "Genshin Impact in Battle",
    ),
}


def short_title(source, mode, index=0):
    titles = DELTA_TITLES if mode == "kill-montage" else GENSHIN_TITLES[mode]
    seed = int.from_bytes(hashlib.sha256(Path(source).name.encode("utf-8")).digest()[:8], "big")
    return titles[(seed + index) % len(titles)]


def qualifying_hit(event):
    return event.get("verified") and (event.get("observed") or 0) >= MIN_TITLE_DAMAGE


def low_hit_title(title):
    """Catch older rendered one-hit titles, including Indian digit grouping."""
    hit = re.search(r"([0-9][0-9,]*)\s+damage\s+(?:in\s+one\s+hit|hit)\b", title or "", re.I)
    return bool(hit and int(hit[1].replace(",", "")) < MIN_TITLE_DAMAGE)


def genshin_full_title(mode, verified_damage=None, named_title=None):
    if mode == "verified-damage" and verified_damage and verified_damage >= MIN_TITLE_DAMAGE:
        return f"I Landed a {verified_damage:,} Damage Hit | Genshin Impact"
    if named_title:
        return named_title
    return {
        "verified-damage": "My Big Damage Combat Session | Genshin Impact",
        "big-damage": "My Genshin Impact Combat Session",
        "quest-complete": "Finishing the Quest | Genshin Impact",
        "story-or-event": "Exploring the Story | Genshin Impact",
        "combat-burst": "Into the Fight | Genshin Impact Gameplay",
    }.get(mode, "Genshin Impact Gameplay")


def delta_force_full_heading(reels):
    """Use the strongest detected fight as the hook for the full recording."""
    fight = min((cut for reel in reels for cut in reel), key=lambda cut: cut["rank"])
    if fight["kill_cues"] >= 3:
        seconds = max(1, ceil(fight["burst_seconds"]))
        return f"I Landed {fight['kill_cues']} Eliminations in {seconds} Seconds | Delta Force", fight["last_cue"]
    return "My Frontline Fight | Delta Force Gameplay", fight["last_cue"]


def delta_force_fights(kills, duration):
    """Rank non-overlapping fights before any format-specific length limits."""
    fights = []
    for hit in sorted(kills, key=lambda hit: hit["time"]):
        when = hit["time"]
        if not fights or when - fights[-1][-1]["time"] > 6 or when - fights[-1][0]["time"] > 13:
            fights.append([hit.copy()])
        elif when - fights[-1][-1]["time"] >= 0.5:
            fights[-1].append(hit.copy())
        elif hit["confidence"] > fights[-1][-1]["confidence"]:
            fights[-1][-1]["confidence"] = hit["confidence"]

    ranked = []
    for fight in fights:
        first, last = fight[0]["time"], fight[-1]["time"]
        lead, tail = (2.5, 1.5) if len(fight) > 1 else (2.0, 1.2)
        start, end = max(0, first - lead), min(duration, last + tail)
        if end <= start:
            continue
        # Count stays the first priority. Compare pace using the full intended
        # lead and tail so a cut at the recording boundary gets no speed bonus.
        pace = 1 / (1 + (last - first) / (3 * len(fight)))
        confidence = sum(hit["confidence"] for hit in fight) / len(fight)
        context = (end - start) / (last - first + lead + tail)
        score = round(45 * pace + 35 * confidence + 20 * context, 2)
        ranked.append((len(fight), score, start, end, first, last))
    ranked.sort(key=lambda fight: (-fight[0], -fight[1], fight[2]))

    available = []
    for hits, score, start, end, first, last in ranked:
        if any(start < cut["end"] and end > cut["start"] for cut in available):
            continue
        available.append({"start": start, "end": end, "kill_cues": hits,
                          "fight_score": score, "rank": len(available) + 1,
                          "burst_seconds": last - first, "first_cue": first, "last_cue": last})

    return available


def delta_force_reels(kills, duration):
    """Pack ranked events into chronological, compact Warfare edits."""
    groups, current = [], []
    for cut in delta_force_fights(kills,duration):
        start = max(0,cut["first_cue"]-1.2)
        end = min(duration,cut["last_cue"]+.8)
        if sum(c["end"]-c["start"] for c in current)+end-start>DELTA_MAX_SECONDS:
            if sum(c["end"]-c["start"] for c in current)>=DELTA_MIN_SECONDS:
                groups.append(current)
                current = []
            else:
                continue
        current.append(dict(cut,start=start,end=end))
    if sum(c["end"]-c["start"] for c in current)>=DELTA_MIN_SECONDS:
        groups.append(current)
    return [sorted(group,key=lambda c:c["start"]) for group in groups[:DELTA_MAX_REELS]]


def render_delta_force(source, destination, cuts, *, editorial=None, sfx_events=(), transition_events=()):
    if __package__:
        from . import vertical_renderer
    else:
        import vertical_renderer
    audio = any(t["codec_type"]=="audio" for t in vertical_renderer.probe(source)["streams"])
    clips = [dict(c,path=source,audio=audio,kill_feed=True) for c in cuts]
    ed = editorial if isinstance(editorial, dict) else {}
    hooks = ["Bhai, yeh aim dekha?", "Bhai, kitne aur aayenge?", "Ek aur? Sach mein?", "Bhai, yeh kaise kar diya?"]
    hook = str(ed.get("top_hook_text") or "").strip() or hooks[int(cuts[0]["start"])%len(hooks)]
    total = sum(c["end"]-c["start"] for c in clips)
    ed_callouts = ed.get("silent_callouts") or []
    if ed_callouts:
        callouts = [
            {
                "relative_start_sec": float(c["relative_start_sec"]),
                "relative_end_sec": float(c["relative_end_sec"]),
                "text": str(c["text"]),
            }
            for c in ed_callouts
            if isinstance(c, dict) and "relative_start_sec" in c and "relative_end_sec" in c and c.get("text")
        ]
        captions = [(c["relative_start_sec"], c["relative_end_sec"], 1, c["text"]) for c in callouts]
    else:
        callout_start = max(0, total-1.6)
        captions = [(callout_start, total, 1, "Kya nishana tha!")]
        callouts = [{"relative_start_sec": callout_start, "relative_end_sec": total, "text": "Kya nishana tha!"}]
    vertical_renderer.render(
        clips, destination, vertical_renderer.SOLO, hook, captions,
        sfx_events=sfx_events, transition_events=transition_events,
        editorial=editorial, callouts=callouts,
    )


def _impact(event, mode, largest):
    """Map different units (damage, OCR confidence, mixed action) to 0..1."""
    if mode in {"verified-damage", "big-damage"}:
        # A small hit should not automatically beat a quest just because
        # it was the only damage reading in the recording.
        damage = event.get("observed", 0)
        return 0.6 * sqrt(damage / largest) + 0.4 * min(1, sqrt(damage / 100000))
    if mode in {"combat-burst", "arena-action", "motion-and-audio"}:
        return min(1, event["confidence"] / 2)
    if mode == "story-or-event":
        return 0.65
    if mode == "quest-complete":
        return 0.85
    return min(1, event["confidence"])


def _distinct_events(anchors, mode):
    # A lingering success banner or subtitle can be read at several samples.
    last_seen = {}
    for event in sorted(anchors, key=lambda row: row["time"]):
        if mode in {"mission-result", "quest-complete", "story-or-event"}:
            key = event.get("caption") or event.get("reason", mode)
            gap = event["time"] - last_seen.get(key, -100)
            last_seen[key] = event["time"]
            if gap <= 20:
                continue
        yield event


def choose_window(duration, anchors, length, minimum_hits=1, lead=9, *,
                  mode="", activity=(), details=None):
    """Score a whole clip at each event, retaining the requested lead when possible."""
    # Rank in the original context window, then trim around the winning event.
    length = min(max(length, MIN_SECONDS), 130, int(duration))
    if length < MIN_SECONDS:
        return None
    events = [row for row in _distinct_events(anchors, mode) if 0 <= row["time"] < duration]
    largest = max((event.get("observed", 1) for event in events), default=1)
    windows = {}
    for cue in events:
        start = max(0, min(cue["time"] - lead, duration - length))
        if start in windows:
            continue
        end = start + length
        inside = [row for row in events if start <= row["time"] < end]
        if len(inside) < minimum_hits:
            continue
        if mode == "elimination-streak" and not any(
            0 < right["time"] - left["time"] <= 20 for left, right in zip(inside, inside[1:])
        ):
            continue
        strongest = max(inside, key=lambda row: _impact(row, mode, largest))
        peak = strongest["time"]
        # Give a brief setup and follow-through even when the peak is near an edge.
        context = min(1, (peak - start) / 5, (end - peak) / 3)
        samples = activity[round(start * 2):round(end * 2)]
        components = {
            "impact": round(60 * _impact(strongest, mode, largest), 2),
            "additional_events": min(15, 5 * (len(inside) - 1)),
            "sustained_activity": round(15 * sum(samples) / (2 * length), 2),
            "context": round(10 * context, 2),
        }
        windows[start] = {"score": round(sum(components.values()), 2), "points": components,
                          "peak_seconds": peak, "event_count": len(inside),
                          "first_cue_seconds": min(row["time"] for row in inside)}
        hits = [row["time"] for row in inside if row.get("kind") == "elimination"
                or (mode in {"verified-damage", "big-damage"} and row.get("verified"))]
        if hits:
            windows[start]["first_hit_seconds"] = min(hits)
        if mode == "verified-damage" and strongest.get("verified"):
            windows[start]["verified_damage"] = strongest["observed"]
    if not windows:
        return None
    start = max(windows, key=lambda t: windows[t]["score"])
    if details is not None:
        details.update(windows[start])
    if __package__:
        from . import shorts_editor
    else:
        import shorts_editor
    cut = shorts_editor.solo_window(duration,windows[start]["peak_seconds"],activity)
    if cut and details is not None:
        inside = [r["time"] for r in events if cut[0]<=r["time"]<=sum(cut)]
        details["first_cue_seconds"] = min(inside,default=windows[start]["peak_seconds"])
        if details.get("first_hit_seconds") is not None and details["first_hit_seconds"]<cut[0]:
            details["first_hit_seconds"] = windows[start]["peak_seconds"]
    return cut


def read_sample(source, timestamp):
    result = run_video([
        "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", str(timestamp),
        "-i", str(source), "-frames:v", "1", "-vf", "scale=960:540",
        "-f", "image2pipe", "-vcodec", "bmp", "-",
    ], capture_output=True, timeout=30)
    result.check_returncode()
    encoded = result.stdout
    return cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR) if encoded else None


def genshin_damage_numbers(rows, region, boxes=None):
    """Reject green healing and stat labels before ranking nearby combat cues."""
    values = []
    height, width = region.shape[:2]
    for box, text, score in rows or ():
        text = text.strip().replace(",", "")
        if score < .78 or not re.fullmatch(r"[1-9][0-9]{3,7}", text):
            continue
        coords = np.asarray(box)
        left, top = np.maximum(0, coords.min(axis=0).astype(int))
        right, bottom = np.minimum((width, height), coords.max(axis=0).astype(int) + 1)
        if right <= left or bottom <= top:
            continue
        hsv = cv2.cvtColor(region[top:bottom, left:right], cv2.COLOR_BGR2HSV)
        hue, saturation, value = cv2.split(hsv)
        green = (hue >= 37) & (hue <= 83) & (saturation >= 110) & (value >= 140)
        if green.mean() < .18:
            number = int(text)
            values.append(number)
            if boxes is not None:
                boxes.setdefault(number, []).append(((left + right) / 2, (top + bottom) / 2))
    return values


def genshin_cues(source, duration, action, *, challenge_scan=None):
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    visual = None
    if challenge_scan is not None:
        from clipsurge.senses import visual_states

        print("Scanning Genshin for challenge HUD, menus and combat flashes.", flush=True)
        visual = visual_states(source, duration, fps=1)
    capture = open_capture(source)
    try:
        def sample(timestamp):
            if capture.isOpened() and capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000):
                ok, frame = capture.read()
                if ok:
                    actual = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
                    if abs(actual - timestamp) <= .12:
                        return cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA)
            return read_sample(source, timestamp)

        return scan_genshin_samples(sample, reader, duration, action,
                                    visual=visual, challenge_scan=challenge_scan)
    finally:
        capture.release()


def scan_genshin_samples(sample, reader, duration, action, *, visual=None, challenge_scan=None):
    action_times = {row["time"] for row in action if 0 <= row["time"] < duration}
    step = max(6, int(duration / 58) + 1)
    bursts = []
    menus = []
    hud = []
    if challenge_scan is not None:
        step = 5
        flash = (visual or {}).get("flash", ())
        # Keep a local peak per eight-second interval so later chambers get OCR too.
        for left in range(0, min(len(flash), ceil(duration)), 8):
            band = flash[left:left + 8]
            peak = left + int(np.argmax(band))
            if peak < duration and flash[peak] >= .32:
                bursts.append(peak)
        menus.extend((max(0, t - 1), min(duration, t + 1))
                     for t, value in enumerate((visual or {}).get("menu", ()))
                     if t < duration and value >= .8)
    peaks = action_times.union(bursts)
    times = sorted(peaks | set(range(3, ceil(duration), step)))
    damage, story = [], []
    previous_damage = {}
    damage_positions = {}
    matches = []
    for timestamp in times:
        frame = sample(timestamp)
        if frame is None:
            continue
        subtitle_rows, _ = reader(frame[384:504, 120:840])
        lines = visible_text(subtitle_rows, .82)
        hud_lines = []
        if challenge_scan is not None:
            top_rows, _ = reader(frame[15:135, 160:800])
            left_rows, _ = reader(frame[:180, :300])
            hud_lines = visible_text(top_rows, .78) + visible_text(left_rows, .78)
            lines += hud_lines
        central = frame[105:475, 200:760]
        in_combat = timestamp in peaks
        inspect_center = in_combat or matches or classify_genshin_challenge(hud_lines)
        center_rows, _ = reader(central) if inspect_center else (None, None)
        center_lines = visible_text(center_rows, .78)
        if challenge_scan is not None:
            hud_lines.extend(center_lines)
            hud.append((timestamp, hud_lines))
            if kind := classify_genshin_challenge(hud_lines):
                matches.append((timestamp, kind))
        if is_menu(lines + center_lines):
            if challenge_scan is not None:
                menus.append((max(0, timestamp - 3), min(duration, timestamp + 3)))
            continue
        positions = {}
        values = genshin_damage_numbers(center_rows if in_combat else None, central, positions)
        fresh = [value for value in values if timestamp - previous_damage.get(value, -100) > 4]
        previous_damage = {value: timestamp for value in values}
        if fresh:
            largest = max(fresh)
            damage_positions[timestamp] = positions[largest]
            damage.append({"time": timestamp, "confidence": float(np.log10(largest)),
                           "observed": largest, "verified": False})
        event = game_result("genshin impact", lines + center_lines)
        dialogue = next((line.casefold() for line in visible_text(subtitle_rows, .82)
                         if len(re.findall(r"[^\W\d_]{2,}", line)) >= 6), None)
        if event or dialogue:
            story.append({"time": timestamp, "confidence": 2.0 if event else 1.0,
                          "reason": event or "subtitle candidate", "verified": bool(event),
                          "caption": None if event else dialogue})
    challenge_type = None
    if matches:
        counts = {kind: sum(other == kind for _, other in matches) for kind in GENSHIN_CHALLENGES}
        abyss, theater = counts.values()
        if abyss != theater:
            challenge_type = max(counts, key=counts.get)
    if challenge_type:
        stage_pattern = GENSHIN_CHALLENGE_HUD[challenge_type]
        stages = []
        for timestamp, lines in hud:
            for line in lines:
                stage = next((int(match[1]) for match in stage_pattern.finditer(line) if match[1]), None)
                if stage and stage <= (12 if challenge_type == "spiral-abyss" else 10):
                    stages.append((timestamp, stage))
                    break
        challenge_scan.update(
            challenge_type=challenge_type, stages=stages, menus=menus,
            markers=sorted({t for t, kind in matches if kind == challenge_type} | {t for t, _ in stages}),
            bursts=bursts,
        )

    ranked = sorted((row for row in damage if row["time"] + .2 < duration),
                    key=lambda row: row["observed"], reverse=True)
    # Spread verification across a challenge recording instead of spending all checks on one fight.
    batches = {}
    for row in ranked:
        bucket = int(row["time"] // 90) if challenge_type else 0
        batches.setdefault(bucket, []).append(row)
    check_rate = 2 if challenge_type else 6
    selected, nearby = [], []
    for batch in batches.values():
        picks, nearby = [], []
        for row in batch:
            if len(picks) == check_rate:
                break
            if any(abs(row["time"] - pick["time"]) < 8 for pick in picks):
                nearby.append(row)
            else:
                picks.append(row)
        selected.extend(picks + nearby[:check_rate - len(picks)])
    for row in selected:
        timestamp = row["time"]
        followup = sample(timestamp + .2)
        if followup is None:
            continue
        region = followup[105:475, 200:760]
        adjacent_rows, _ = reader(region)
        new_positions = {}
        genshin_damage_numbers(adjacent_rows, region, new_positions)
        row["verified"] = not is_menu(visible_text(adjacent_rows, .78)) and any(
            3 <= (abs(x - xx) + abs(y - yy)) <= 110
            for x, y in damage_positions[timestamp]
            for xx, yy in new_positions.get(row["observed"], ())
        )
    return damage, story


def genshin_challenge_highlights(scan, damage, story, action, activity, duration):
    """Rank sustained combat and confirmed results inside menu-free intervals."""
    spans = []
    start = 0
    for left, right in sorted(scan["menus"]):
        if left > start:
            spans.append((start, left))
        start = max(start, right)
    if start < duration:
        spans.append((start, duration))

    kind = scan["challenge_type"]
    stage_at = sorted(scan["stages"])
    combat = [(t, "burst", 0) for t in scan["bursts"]]
    combat += [(row["time"], "motion", 0) for row in action]
    combat += [(row["time"], "damage", row["observed"]) for row in damage if qualifying_hit(row)]
    combat += [(row["time"], "clear", 0) for row in story if row["verified"]
               and row["reason"] in {"floor cleared", "challenge completed", "act cleared",
                                     "performance completed", "chamber cleared"}]
    ranked = []
    for left, right in spans:
        events = sorted(event for event in combat if left <= event[0] < right)
        for t, event, amount in events:
            if event == "motion" or not any(-12 <= t - marker <= 180 for marker in scan["markers"]):
                continue
            start = max(left, t - (24 if event == "clear" else 15))
            end = min(right, t + 10)
            if end - start < 8:
                continue
            nearby = [(when, cue, value) for when, cue, value in events if start <= when < end]
            hits = [value for _, cue, value in nearby if cue == "damage"]
            burst_count = len({int(when // 4) for when, cue, _ in nearby if cue == "burst"})
            motion_count = sum(cue == "motion" for _, cue, _ in nearby)
            active = activity[int(start * 2):ceil(end * 2)]
            density = float(np.mean(active)) if len(active) else 0
            cleared = any(cue == "clear" for _, cue, _ in nearby)
            if not (cleared or hits
                    or (burst_count >= 2 and density >= .48 and (motion_count or burst_count >= 3))):
                continue
            stage = next((n for when, n in reversed(stage_at) if when <= t + 2), None)
            prestige = bool(stage and stage >= (11 if kind == "spiral-abyss" else 7))
            score = (
                22 * cleared + min(35, max(hits, default=0) / 3000)
                + 4 * min(len(hits), 4) + 5 * min(burst_count, 4)
                + 15 * density + 6 * prestige
            )
            # Prefer the strongest actual frame for thumbnails and clip metadata.
            peak, _, _ = max(nearby, key=lambda row: (
                row[1] == "damage", row[2], row[1] == "clear",
            ))
            hit_times = [when for when, cue, _ in nearby if cue == "damage"]
            if __package__:
                from . import shorts_editor
            else:
                import shorts_editor
            window = shorts_editor.solo_window(min(duration,right),peak,activity)
            if not window or window[0]<left:
                continue
            start,short_length = window
            hit_times = [t for t in hit_times if start<=t<=start+short_length]
            ranked.append({
                "start": start, "length": short_length,
                "stage": stage, "verified_damage": max(hits, default=0),
                "clear": cleared, "burst_count": burst_count, "score": round(score, 2),
                "peak_seconds": peak,
                "first_cue_seconds": next((when for when, cue, _ in nearby if cue != "motion" and start<=when<=start+short_length),peak),
                "first_hit_seconds": min(hit_times, default=None),
                "clean_end": right,
            })
    selected = []
    for clip in sorted(ranked, key=lambda row: -row["score"]):
        if any(clip["start"] < other["start"] + other["length"] + 4
               and other["start"] < clip["start"] + clip["length"] + 4 for other in selected):
            continue
        selected.append(clip)
    return selected


def abyss_openings(clips, next_opening, preferred=None):
    """Test a one-second preroll on verified hits when both edits can use the same duration."""
    if next_opening is None:
        return clips
    result = [clip.copy() for clip in clips]
    # Assign independently of score. Keep the ranked export order for publishing.
    chronological = sorted(result, key=lambda clip: clip["start"])
    ends = [clip["start"] for clip in chronological[1:]] + [float("inf")]
    for clip, next_start in zip(chronological, ends):
        start, hit = clip["start"], clip["first_hit_seconds"]
        if hit is None or hit - start < 3:
            continue
        tight_start = hit - 1
        if tight_start > clip["first_cue_seconds"] or tight_start + clip["length"] > min(next_start, clip["clean_end"]):
            continue
        clip["opening_variant"] = preferred or ("standard", "tight")[next_opening % 2]
        clip["opening_experiment"] = preferred is None
        if clip["opening_variant"] == "tight":
            clip["start"] = tight_start
        next_opening += 1
    return result


def genshin_challenge_metadata(challenge_type, clip=None):
    name = GENSHIN_CHALLENGES[challenge_type]
    tags = ["Genshin Impact", name]
    if clip is None:
        return {
            "full_title": f"{name} Full Run | Genshin Impact",
            "full_description": f"Full {name} run in Genshin Impact, including team setup, combat, and results.\n\n"
                                f"#GenshinImpact #{name.replace(' ', '')}",
            "tags": tags,
        }
    stage = clip["stage"]
    heading = name
    if stage:
        stage_label = f"{'Floor' if challenge_type == 'spiral-abyss' else 'Act'} {stage}"
        heading += f" {stage_label}"
        tags.append(stage_label)
    damage = clip["verified_damage"]
    highlight = (f"{damage:,} Damage" if damage >= MIN_TITLE_DAMAGE
                 else "Clear" if clip["clear"] else "Combat Highlights")
    return {"title": f"{heading} — {highlight} | Genshin Impact", "tags": tags}


def genshin_clip_metadata(source, start, length, mode, upcoming_materials=None):
    from clipsurge.genshin_roster import named_title, names_in_text, roster

    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return None, False, []
    reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    lines = []
    activity_lines = []
    for fraction in (.2, .45, .7):
        try:
            frame = read_sample(source, start + length * fraction)
        except (subprocess.SubprocessError, OSError):
            continue
        if frame is None:
            continue
        for region in (frame[30:230, 80:880], frame[200:500, 150:810]):
            rows, _ = reader(region)
            activity_lines.extend(visible_text(rows, .82))
        # Dialogue at the bottom and party names on the right.
        regions = [frame[384:504, 120:840]]
        if mode not in {"story-or-event", "quest-complete"}:
            regions = [frame[120:410, 715:960]]
        for region in regions:
            rows, _ = reader(region)
            visible = visible_text(rows, .88)
            if not is_menu(visible):
                lines.extend(visible)
    names = roster() if lines else set()
    title = named_title(lines, names, mode)
    tags = names_in_text(lines, names)
    domain = any(re.search(
        r"\b(?:domain of (?:blessing|mastery|forgery)|domain materials|domain rewards)\b", line, re.I,
    ) for line in activity_lines)
    if domain:
        tags += ["Genshin Impact Domains", "Material Farming"]
        for character, materials in (upcoming_materials or {}).items():
            if names_in_text(lines + activity_lines, [character]) or names_in_text(activity_lines, materials):
                tags.append(character)
    return title, domain, list(dict.fromkeys(tags))


def world_war_z_results(source, duration, action):
    """Check a capped set of likely end-of-mission timestamps."""
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    peaks = sorted(action, key=lambda row: -row["confidence"])[:5]
    times = {row["time"] for row in peaks} | {max(0, duration - offset) for offset in (2, 8, 20)}
    events = []
    for timestamp in sorted(times):
        frame = read_sample(source, timestamp)
        if frame is None:
            continue
        rows, _ = reader(frame[45:400, 110:850])
        result = game_result("world war z", visible_text(rows, .80))
        if result:
            events.append({"time": timestamp, "confidence": 1.0, "reason": result})
    return events


def fortnite_eliminations(source, duration, action):
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    step = max(4, int(duration / 100) + 1)
    times = set(range(2, int(duration), step))
    for event in action:
        times.update(round(event["time"] + offset, 1) for offset in (-2, 0, 2, 4))
    capture = open_capture(source)
    confirmed = []
    seen_banners = {}
    try:
        for time in sorted(times):
            if not 0 <= time < duration:
                continue
            capture.set(cv2.CAP_PROP_POS_MSEC, time * 1000)
            ok, frame = capture.read()
            if not ok:
                continue
            height, width = frame.shape[:2]
            hud = frame[int(height * .16):int(height * .78), int(width * .18):int(width * .82)]
            if hud.shape[1] > 900:
                hud = cv2.resize(hud, (900, round(hud.shape[0] * 900 / hud.shape[1])),
                                 interpolation=cv2.INTER_AREA)
            lines, _ = reader(hud)
            visible = visible_text(lines, .65)
            if is_menu(visible) or any(PLAYER_DEFEAT.search(line) for line in visible):
                continue
            victory = game_result("fortnite", visible)
            if victory:
                if not any(row["kind"] == "victory" for row in confirmed):
                    confirmed.append({"time": time, "confidence": 1.0, "kind": "victory"})
                continue
            for _, text, score in lines or ():
                match = re.search(r"\beliminated\s*[:!-]?\s+(\S.*)", text.strip(), re.I)
                if score < .65 or not match:
                    continue
                banner = re.sub(r"\W+", "", match.group(1).casefold())
                last_seen = seen_banners.get(banner, -100)
                seen_banners[banner] = time
                if banner and time - last_seen > 8:
                    confirmed.append({"time": time, "confidence": float(score), "kind": "elimination"})
                break
    finally:
        capture.release()
    return confirmed


def optional_ocr(detector, source, duration, action, fallback):
    try:
        return detector(source, duration, action)
    except ImportError:
        print("Local OCR unavailable. Using motion candidates for review.", flush=True)
        return fallback


def plan(source, game, duration, action, previous=None, *, activity=(), details=None, genshin_events=None):
    if game == "fortnite":
        events = optional_ocr(fortnite_eliminations, source, duration, action, [])
        victories = [row for row in events if row.get("kind") == "victory"]
        eliminations = [row for row in events if row.get("kind", "elimination") == "elimination"]
        streaks = [row for row in eliminations if any(
            0 < abs(row["time"] - other["time"]) <= 20 for other in eliminations
        )]
        choices = [
            ("victory-royale", "Fortnite Victory Royale", victories, 80, 1, 70),
            ("elimination-streak", "Fortnite Elimination Streak", streaks, 80, 2, 12),
            ("elimination-with-context", "Fortnite Elimination Highlights", eliminations, 55, 1, 16),
            ("arena-action", "Fortnite Battle Highlights", action, 60, 1, 15),
        ]
    elif game == "world-war-z":
        results = optional_ocr(world_war_z_results, source, duration, action, [])
        choices = [
            ("mission-result", "World War Z Mission Highlights", results, 80, 1, 70),
            ("arena-action", "World War Z Gameplay Highlights", action, 65, 1, 15),
        ]
    else:
        damage, story = (
            genshin_events if genshin_events is not None
            else optional_ocr(genshin_cues, source, duration, action, ([], []))
        )
        choices = [
            ("verified-damage", "Genshin Impact Damage Highlights",
             [row for row in damage if qualifying_hit(row)], 55, 1, 12),
            ("quest-complete", "Genshin Impact Quest Highlights",
             [row for row in story if row.get("verified")], 75, 1, 64),
            ("story-or-event", "Genshin Impact Story and Event Moments", story, 90, 1, 20),
            ("combat-burst", "Genshin Impact Combat Highlights", action, 65, 1, 12),
        ]
    # Preserve victory/streak/result priorities. Genshin compares like evidence
    # together; diversity resolves equal scores only.
    tiers = {"verified-damage": 2, "quest-complete": 2, "big-damage": 1,
             "story-or-event": 1, "combat-burst": 0}
    best = None
    best_key = None
    for index, (name, title, anchors, length, hits, lead) in enumerate(choices):
        tier = tiers.get(name, -index)
        if best_key is not None and tier < best_key[0]:
            break
        ranking = {}
        window = choose_window(duration, anchors, length, hits, lead,
                               mode=name, activity=activity, details=ranking)
        if window:
            key = (tier, ranking["score"], name != previous)
            if best_key is None or key > best_key:
                best_key = key
                best = (name, title, *window)
                if details is not None:
                    details.update(ranking)
    return best


def render(source, destination: Path, start, length, *, challenge=False, has_audio=True,
           hook="Bhai, yeh kya hua?", editorial=None, sfx_events=(), transition_events=()):
    if __package__:
        from . import vertical_renderer
    else:
        import vertical_renderer
    vertical_renderer.render(
        [dict(path=source,start=start,end=start+length,audio=has_audio)],
        destination, vertical_renderer.SOLO, hook,
        sfx_events=sfx_events, transition_events=transition_events, editorial=editorial,
    )
