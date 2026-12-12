"""Local presets for Delta Force, Fortnite, and Genshin Impact."""
import hashlib
import re
import subprocess
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from clipsurge.workload import check_render_space
from clipsurge.game_signals import PLAYER_DEFEAT, game_result, is_menu, visible_text


MIN_SECONDS = 60
MAX_SECONDS = 130
DELTA_MAX_REELS = 5

DELTA_TITLES = (
    "Delta Force Kill Compilation", "Delta Force Top Moments",
    "Delta Force Firefights", "Delta Force Kill Streaks",
    "Delta Force Combat Moments", "Delta Force Eliminations",
    "Delta Force Frontline Action", "Delta Force Best Fights",
    "Delta Force In the Heat of Battle", "Delta Force Kills and Close Calls",
)
GENSHIN_TITLES = {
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


def delta_force_reels(kills, duration):
    """Keep the strongest fights together and split at fight boundaries."""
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
        lead, tail = (4, 2.5) if len(fight) > 1 else (3, 2)
        start, end = max(0, first - lead), min(duration, last + tail)
        if end <= start:
            continue
        density = len(fight) / (end - start)
        confidence = sum(hit["confidence"] for hit in fight) / len(fight)
        ranked.append((len(fight), density, confidence, start, end))
    ranked.sort(key=lambda fight: (-fight[0], -fight[1], -fight[2], fight[3]))

    available = []
    for hits, _, _, start, end in ranked:
        if any(start < cut["end"] and end > cut["start"] for cut in available):
            continue
        available.append({"start": start, "end": end, "kill_cues": hits})

    groups = [[]]
    lengths = [0]
    for cut in available:
        length = cut["end"] - cut["start"]
        if lengths[-1] + length > MAX_SECONDS:
            if len(groups) == DELTA_MAX_REELS:
                break
            groups.append([])
            lengths.append(0)
        groups[-1].append(cut)
        lengths[-1] += length
    if len(groups) > 1 and lengths[-1] < MIN_SECONDS:
        # Move the lowest-ranked fights from the preceding Short to the tail.
        for cut in reversed(groups[-2].copy()):
            length = cut["end"] - cut["start"]
            if lengths[-2] - length < MIN_SECONDS:
                continue
            groups[-2].remove(cut)
            groups[-1].insert(0, cut)
            lengths[-2] -= length
            lengths[-1] += length
            if lengths[-1] >= MIN_SECONDS:
                break
    return [
        sorted(group[1:], key=lambda cut: cut["start"]) + group[:1]
        for group, length in zip(groups, lengths) if length >= MIN_SECONDS
    ]


def render_delta_force(source, destination, cuts):
    check_render_space(destination, sum(cut["end"] - cut["start"] for cut in cuts), copies=2)
    with TemporaryDirectory(dir=destination.parent) as directory:
        work = Path(directory)
        segments = []
        for index, cut in enumerate(cuts):
            filename = f"fight-{index}.mp4"
            render(source, work / filename, cut["start"], cut["end"] - cut["start"])
            segments.append(f"file '{filename}'")
        manifest = work / "fights.ffconcat"
        manifest.write_text("\n".join(segments) + "\n", encoding="ascii")
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-f", "concat", "-safe", "1",
            "-i", str(manifest), "-t", str(MAX_SECONDS - 0.05),
            "-c", "copy", "-movflags", "+faststart", str(destination),
        ], check=True)


def choose_window(duration, anchors, length, minimum_hits=1, lead=9):
    """Choose a continuous window containing at least one verified cue."""
    length = min(max(length, MIN_SECONDS), MAX_SECONDS, int(duration))
    if length < MIN_SECONDS:
        return None
    windows = {}
    for cue in anchors:
        start = max(0, min(cue["time"]-lead, duration-length))
        events = [event for event in anchors if start <= event["time"] <= start+length-1]
        if len(events) >= minimum_hits:
            windows[start] = sum(event["confidence"] for event in events)
    if not windows:
        return None
    ranked = sorted(windows, key=windows.get, reverse=True)
    start = ranked[0]
    return start, length


def read_sample(source, timestamp):
    encoded = subprocess.check_output([
        "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", str(timestamp),
        "-i", str(source), "-frames:v", "1", "-vf", "scale=960:540",
        "-f", "image2pipe", "-vcodec", "bmp", "-",
    ], timeout=30)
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


def genshin_cues(source, duration, action):
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    capture = cv2.VideoCapture(str(source))
    try:
        def sample(timestamp):
            if capture.isOpened() and capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000):
                ok, frame = capture.read()
                if ok:
                    actual = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
                    if abs(actual - timestamp) <= .12:
                        return cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA)
            return read_sample(source, timestamp)

        return scan_genshin_samples(sample, reader, duration, action)
    finally:
        capture.release()


def scan_genshin_samples(sample, reader, duration, action):
    action_times = [row["time"] for row in action]
    step = max(6, int(duration / 58) + 1)
    times = sorted(set(action_times) | set(range(3, int(duration), step)))
    damage, story = [], []
    previous_damage = {}
    verification_budget = 6
    for timestamp in times:
        frame = sample(timestamp)
        if frame is None:
            continue
        central = frame[105:475, 200:760]
        in_combat = any(abs(timestamp - peak) <= 2 for peak in action_times)
        damage_rows, _ = reader(central) if in_combat else (None, None)
        subtitle_rows, _ = reader(frame[384:504, 120:840])
        lines = visible_text(subtitle_rows, .82)
        if is_menu(lines + visible_text(damage_rows, .78)):
            continue
        positions = {}
        values = genshin_damage_numbers(damage_rows, central, positions)
        fresh = [value for value in values if timestamp - previous_damage.get(value, -100) > 4]
        previous_damage = {value: timestamp for value in values}
        if fresh:
            largest = max(fresh)
            verified = False
            if verification_budget and timestamp + .2 < duration:
                verification_budget -= 1
                followup = sample(timestamp + .2)
                if followup is not None:
                    region = followup[105:475, 200:760]
                    adjacent_rows, _ = reader(region)
                    new_positions = {}
                    genshin_damage_numbers(adjacent_rows, region, new_positions)
                    verified = not is_menu(visible_text(adjacent_rows, .78)) and any(
                        3 <= (abs(x - xx) + abs(y - yy)) <= 110
                        for x, y in positions[largest]
                        for xx, yy in new_positions.get(largest, ())
                    )
            damage.append({"time": timestamp, "confidence": float(np.log10(largest)),
                           "observed": largest, "verified": verified})
        event = game_result("genshin impact", lines)
        dialogue = any(len(re.findall(r"[^\W\d_]{2,}", line)) >= 6 for line in lines)
        if event or dialogue:
            story.append({"time": timestamp, "confidence": 2.0 if event else 1.0,
                          "reason": event or "subtitle candidate", "verified": bool(event)})
    return damage, story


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
    capture = cv2.VideoCapture(str(source))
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


def plan(source, game, duration, action, previous=None):
    rng = Random()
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
        damage, story = optional_ocr(genshin_cues, source, duration, action, ([], []))
        choices = [
            ("verified-damage", "Genshin Impact Damage Highlights",
             [row for row in damage if row.get("verified")], 55, 1, 12),
            ("quest-complete", "Genshin Impact Quest Highlights",
             [row for row in story if row.get("verified")], 75, 1, 64),
            ("big-damage", "Genshin Impact Damage Highlights", damage, 55, 1, 12),
            ("story-or-event", "Genshin Impact Story and Event Moments", story, 90, 1, 20),
            ("combat-burst", "Genshin Impact Combat Highlights", action, 65, 1, 12),
        ]
    # Rotate between usable ideas. Fall back to the previous idea when it is the only one supported.
    available = []
    for name,title,anchors,length,hits,lead in choices:
        window = choose_window(duration,anchors,length,hits,lead)
        if window:
            available.append((name,title,*window))
    if game != "genshin-impact":
        return available[0] if available else None
    verified = [entry for entry in available if entry[0] in {"verified-damage", "quest-complete"}]
    if verified:
        return next((entry for entry in verified if entry[0] != previous), verified[0])
    supported = [entry for entry in available if entry[0] != "combat-burst"]
    ranked = [entry for entry in supported if entry[0] != previous]
    return rng.choice(ranked or supported or available) if available else None


def render(source, destination: Path, start, length):
    check_render_space(destination, length)
    subprocess.run(["ffmpeg","-v","error","-nostdin","-threads","4","-ss",str(start),"-i",str(source),
        "-t",str(length),"-map","0:v:0","-map","0:a:0?",
        "-vf","crop=trunc(ih*9/32)*2:ih:(iw-ow)/2:0,scale=1080:1920,setsar=1,fps=30",
        "-c:v","libx264","-threads","4","-preset","veryfast","-crf","20","-pix_fmt","yuv420p",
        "-c:a","aac","-ar","48000","-movflags","+faststart",str(destination)],check=True)
