"""Local presets for Delta Force, Fortnite, and Genshin Impact."""
import re
import subprocess
from pathlib import Path
from random import Random

import cv2
import numpy as np


MIN_SECONDS = 50
MAX_SECONDS = 90


def choose_window(duration, anchors, length, rng, minimum_hits=1, lead=9):
    """Choose a continuous window containing at least one verified cue."""
    length = min(length, MAX_SECONDS, int(duration))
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
    start = rng.choice(ranked[:3])
    return start, length


def genshin_cues(source, duration, action):
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    # Check combat peaks for damage and sample the rest for dialogue/event text.
    times = [row["time"] for row in action]
    step = max(6, int(duration/58)+1)
    times += list(range(3, int(duration), step))
    damage, story = [], []
    for time in sorted(set(times)):
        encoded = subprocess.check_output(["ffmpeg","-v","error","-nostdin","-threads","2","-ss",str(time),
            "-i",str(source),"-frames:v","1","-vf","scale=960:540","-f","image2pipe","-vcodec","bmp","-"])
        if not encoded:
            continue
        frame = cv2.imdecode(np.frombuffer(encoded,np.uint8),cv2.IMREAD_COLOR)
        result, _ = reader(frame[105:475,200:760])
        values = [int(row[1].replace(",","")) for row in result or []
                  if re.fullmatch(r"[1-9][\d,]{3,7}",row[1]) and row[2] >= .78]
        if values:
            damage.append({"time":time,"confidence":float(np.log10(max(values))),"observed":max(values)})
        result, _ = reader(frame[384:504,120:840])
        lines = [row[1].strip() for row in result or [] if row[2] >= .82]
        event = any(re.search(r"\b(challenge completed|quest completed|event complete|floor cleared)\b", line,re.I) for line in lines)
        dialogue = any(len(re.findall(r"[a-zA-Z]{2,}",line)) >= 6 for line in lines)
        if event or dialogue:
            story.append({"time":time,"confidence":2.0 if event else 1.0})
    return damage, story


def fortnite_eliminations(source, duration, action):
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    step = max(4, int(duration / 100) + 1)
    times = set(range(2, int(duration), step))
    for event in action:
        times.update(round(event["time"] + offset, 1) for offset in (-2, 0, 2, 4))
    capture = cv2.VideoCapture(str(source))
    confirmed = []
    try:
        for time in sorted(times):
            if not 0 <= time < duration:
                continue
            capture.set(cv2.CAP_PROP_POS_MSEC, time * 1000)
            ok, frame = capture.read()
            if not ok:
                continue
            height, width = frame.shape[:2]
            hud = frame[int(height*.40):int(height*.78), int(width*.24):int(width*.76)]
            lines, _ = reader(hud)
            for _, text, score in lines or []:
                if score < .65 or not re.search(r"\beliminated\s*\w+", text, re.I):
                    continue
                if re.search(r"\beliminated\s*by\b", text, re.I):
                    continue
                if not confirmed or time - confirmed[-1]["time"] >= 5:
                    confirmed.append({"time": time, "confidence": float(score)})
                break
    finally:
        capture.release()
    return confirmed


def plan(source, game, duration, kills, action, previous=None):
    rng = Random()
    if game == "delta-force":
        choices = [
            ("kill-streak", "Delta Force Kill Streak", kills, 75, 2, 12),
            ("one-minute-action", "One Minute of Delta Force Warfare", kills or action, 60, 1, 16),
            ("kill-with-context", "Delta Force Warfare Highlights", kills, 50, 1, 12),
            ("battle-action", "Delta Force Battle Highlights", action, 65, 1, 12),
        ]
    elif game == "fortnite":
        eliminations = fortnite_eliminations(source, duration, action)
        choices = [
            ("elimination-streak", "Fortnite Elimination Streak", eliminations, 80, 2, 12),
            ("elimination-with-context", "Fortnite Elimination Highlights", eliminations, 55, 1, 16),
            ("arena-action", "Fortnite Battle Highlights", action, 60, 1, 15),
        ]
    else:
        damage, story = genshin_cues(source,duration,action)
        choices = [
            ("big-damage", "Genshin Impact Damage Highlights", damage, 55, 1, 12),
            ("story-or-event", "Genshin Impact Story and Event Moments", story, 90, 1, 20),
            ("combat-burst", "Genshin Impact Combat Highlights", action, 65, 1, 12),
        ]
    # Rotate between usable ideas. Fall back to the previous idea when it is the only one supported.
    available = []
    for name,title,anchors,length,hits,lead in choices:
        window = choose_window(duration,anchors,length,rng,hits,lead)
        if window:
            available.append((name,title,*window))
    alternatives = [entry for entry in available if entry[0] != previous]
    return rng.choice(alternatives or available) if available else None


def render(source, destination: Path, start, length):
    subprocess.run(["ffmpeg","-v","error","-nostdin","-threads","4","-ss",str(start),"-i",str(source),
        "-t",str(length),"-map","0:v:0","-map","0:a:0?",
        "-vf","crop=trunc(ih*9/32)*2:ih:(iw-ow)/2:0,scale=1080:1920,setsar=1,fps=30",
        "-c:v","libx264","-threads","4","-preset","veryfast","-crf","20","-pix_fmt","yuv420p",
        "-c:a","aac","-ar","48000","-movflags","+faststart",str(destination)],check=True)
