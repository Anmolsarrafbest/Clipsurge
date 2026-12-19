"""Offline Delta Force highlight finder for the masterDARK kill feed."""
import argparse
import csv
import hashlib
import json
from random import choice
import subprocess
import sys
import wave
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from clipsurge.video_gpu import accelerated
from clipsurge.workload import check_render_space, encode_video, media_worker, watched_ffmpeg


@accelerated
def detect(source, template, *, fps=4):
    width, height = 450, 210
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-i", str(source),
        "-an", "-vf", f"fps={fps}:start_time=0,scale=1920:1080,crop={width}:{height}:1450:70,format=gray",
        "-threads", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ]
    templates = template if isinstance(template, (tuple, list)) else [template]
    active = []
    confirmed = []
    with watched_ffmpeg(command, "Delta Force scan") as (decoder, advance):
        index = 0
        while data := decoder.stdout.read(width * height):
            advance()
            if len(data) != width * height:
                raise RuntimeError("Incomplete frame from FFmpeg.")
            time = index / fps
            frame = np.frombuffer(data, np.uint8).reshape(height, width)
            edge = cv2.Laplacian(frame, cv2.CV_32F)
            matches_by_template = (cv2.matchTemplate(edge, item, cv2.TM_CCOEFF_NORMED) for item in templates)
            scores = max(matches_by_template, key=lambda score: cv2.minMaxLoc(score[:, :300])[1])
            # The victim name is right-aligned. Use it to reject self-eliminations.
            right_scores = scores[:, 306:]
            left_scores = scores[:, :300]
            matches = []
            for _ in range(4):
                _, confidence, _, (x, y) = cv2.minMaxLoc(left_scores)
                if confidence < 0.57:
                    break
                left_scores[max(0, y-17):y+18] = -1
                if np.max(right_scores[max(0, y-7):y+8]) < 0.48:
                    matches.append((x, y, confidence))
            active = update_feed_tracks(active, confirmed, time, matches)
            index += 1
            if index % (fps*60) == 0:
                print(f"Scanned {int(time)//60 + 1} minute(s)", flush=True)
        if decoder.wait():
            raise RuntimeError("FFmpeg could not decode the recording.")
    confirmed.extend(track for track in active if confirmed_track(track))
    return sorted(confirmed, key=lambda track: track["time"])


def confirmed_track(track):
    return track["hits"] >= 2 and track["confidence"] >= 0.68


def update_feed_tracks(active, confirmed, time, matches):
    """Associate each feed row with at most one track per sampled frame."""
    recent = []
    for track in active:
        if time - track["last"] <= 1:
            recent.append(track)
        elif confirmed_track(track):
            confirmed.append(track)
    pairs = []
    for row, (x, y, _) in enumerate(matches):
        for index, track in enumerate(recent):
            dx, dy = abs(x - track["x"]), y - track["y"]
            if dx <= 3 and -15 <= dy <= 48:
                pairs.append((abs(dy), dx, time - track["last"], row, index))
    updated_rows = set()
    updated_tracks = set()
    for _, _, _, row, index in sorted(pairs):
        if row in updated_rows or index in updated_tracks:
            continue
        x, y, confidence = matches[row]
        track = recent[index]
        track.update(last=time, x=x, y=y, hits=track["hits"] + 1,
                     confidence=max(confidence, track["confidence"]))
        updated_rows.add(row)
        updated_tracks.add(index)
    for row, (x, y, confidence) in enumerate(matches):
        if row not in updated_rows:
            recent.append(dict(time=time, last=time, x=x, y=y, hits=1, confidence=confidence))
    return recent


def load_feed_templates(directory):
    directory = Path(directory)
    paths = [directory / "masterdark-template.png", *sorted(directory.glob("kill-feed-*.png"))]
    templates = []
    for path in paths:
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is None or not (1 <= image.shape[0] <= 210 and 1 <= image.shape[1] <= 130):
            raise ValueError(f"Invalid kill-feed template: {path.name}")
        templates.append(cv2.Laplacian(image, cv2.CV_32F))
    return templates


def transition_enabled(source):
    """Choose one transition policy for the whole montage."""
    return hashlib.sha256(Path(source).name.encode("utf-8")).digest()[0] % 3 != 0


ARROW_PALETTES = (
    ("C2F1FF", "65B5ED"),  # sky blue
    ("C5F9ED", "64CDBB"),  # mint
    ("E7D8FF", "AB89EA"),  # lavender
    ("FFE5B5", "F6B263"),  # warm gold
    ("FFD7EA", "EA90BC"),  # rose
    ("F3F9B8", "B7D667"),  # lime
)


def arrow_palettes():
    """Pick a fresh bright palette for each wipe, avoiding adjacent repeats."""
    previous = None
    while True:
        previous = choice([palette for palette in ARROW_PALETTES if palette != previous])
        yield previous


def arrow_filter(folder, width, height, *, index=0, palette=None):
    """Write a full-frame, 0.45-second double-ended arrow wipe."""
    filename = f"arrow-wipe-{index:02d}.ass"
    fill, edge = palette or next(arrow_palettes())
    def ass_color(rgb):
        return f"&H{rgb[4:6]}{rgb[2:4]}{rgb[:2]}&"

    fill, edge = ass_color(fill), ass_color(edge)
    shoulder = width // 3
    head = width * 5 // 3
    tip = head + shoulder
    trail = max(2, width // 15)
    middle = height // 2
    slides = [
        (fill, f"m 0 {middle} l {shoulder} 0 {head} 0 {tip} {middle} {head} {height} {shoulder} {height}"),
        (edge, f"m 0 {middle} l {shoulder} 0 {shoulder+trail} 0 {trail} {middle} {shoulder+trail} {height} {shoulder} {height}"),
        (edge, f"m {head-trail} 0 l {head} 0 {tip} {middle} {head} {height} {head-trail} {height} {tip-trail} {middle}"),
    ]
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = [
        rf"Dialogue: {i},0:00:00.00,0:00:00.45,Default,,0,0,0,,{{\an7\bord0\shad0\1c{color}\move({-tip},0,{width},0,0,450)\p1}}{shape}"
        for i, (color, shape) in enumerate(slides)
    ]
    (Path(folder) / filename).write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
    return ",ass=" + filename


def write_arrow_whooshes(destination, offsets, duration):
    """Synthesize a soft 450 ms air sweep and place it at each transition."""
    rate = 48000
    count = round(rate * 0.45)
    time = np.linspace(0, 1, count, endpoint=False)
    noise = np.random.default_rng(42).normal(size=count)
    frequencies = np.fft.rfftfreq(count, 1 / rate)
    spectrum = np.fft.rfft(noise)
    low = np.fft.irfft(spectrum * np.exp(-((frequencies - 430) / 390) ** 2), n=count)
    high = np.fft.irfft(spectrum * np.exp(-((frequencies - 1750) / 1050) ** 2), n=count)
    envelope = np.sin(np.pi * time) ** 1.8
    sweep = envelope * ((1 - time) * low + time * high)
    effect = np.round(sweep * (0.25 * 32767 / np.max(np.abs(sweep)))).astype("<i2")
    track = np.zeros(round(duration * rate), dtype="<i2")
    for offset in offsets:
        start = round(offset * rate)
        end = min(start + count, len(track))
        track[start:end] = effect[:end-start]
    with wave.open(str(destination), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(track.tobytes())


def export(source, output, candidates, duration, *, long_form=False):
    source = Path(source).resolve()
    output = Path(output).resolve()
    picks = []
    for candidate in sorted(candidates, key=lambda row: row["confidence"], reverse=True):
        start = max(0, min(candidate["time"]-2.5, duration-4))
        if any(abs(start-other["start"]) < 4 for other in picks):
            continue
        picks.append({**candidate, "start":start})
        if not long_form and len(picks) == 15:
            break
    picks.sort(key=lambda row: row["start"])
    with (output / "review.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["Source start (seconds)", "Source end (seconds)", "Feed time (seconds)", "Match score", "In reel"])
        chosen = {pick["time"] for pick in picks}
        for row in candidates:
            start = max(0, min(row["time"]-2.5, duration-4))
            writer.writerow([start,min(start+4,duration),row["time"],round(row["confidence"],3),row["time"] in chosen])
    if not picks:
        print("No reliable personal kill-feed matches. See review.csv.")
        return
    parts = output / "clips"
    parts.mkdir()
    listing = parts / "cuts.ffconcat"
    names = []
    use_transitions = len(picks) > 1 and transition_enabled(source)
    palettes = arrow_palettes()
    with_sound = use_transitions and subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index",
         "-of", "csv=p=0", str(source)], text=True, timeout=30
    ).strip()
    if with_sound:
        write_arrow_whooshes(parts / "arrow-whoosh.wav", (0,), 0.45)
    for index, pick in enumerate(picks, 1):
        name = f"kill-{index:02d}.mp4"
        names.append(name)
        print(f"Rendering {index}/{len(picks)} from {pick['start']:.2f}s", flush=True)
        transition = ""
        if use_transitions and index > 1:
            transition = arrow_filter(parts, 1080, 1920, index=index, palette=next(palettes))
        audio_input = []
        audio_map = ["-map", "0:a:0?"]
        if with_sound and transition:
            audio_input = ["-i", "arrow-whoosh.wav"]
            audio_map = [
                "-filter_complex",
                "[1:a]aformat=channel_layouts=stereo[sweep];"
                "[0:a][sweep]amix=inputs=2:duration=first:normalize=0,"
                "alimiter=limit=0.89:level=0:latency=1[mix]",
                "-map", "[mix]",
            ]
        encode_video(["ffmpeg","-y","-v","error","-nostdin","-threads","4","-ss",str(pick["start"]),
            "-i",str(source),*audio_input,"-t","4","-map","0:v:0",*audio_map,
            "-vf","crop=trunc(ih*9/32)*2:ih:(iw-ow)/2:0,scale=1080:1920,setsar=1,fps=30" + transition,
            "-c:v","libx264","-threads","4","-preset","veryfast","-crf","20","-pix_fmt","yuv420p",
            "-c:a","aac","-ar","48000",str(parts/name)], cwd=parts)
    listing.write_text("ffconcat version 1.0\n"+"".join(f"file '{name}'\n" for name in names),encoding="utf-8")
    encode_video(["ffmpeg","-y","-v","error","-nostdin","-f","concat","-safe","1","-i",str(listing),
        "-t",str(len(names)*4),"-c","copy","-movflags","+faststart",str(output/"delta-force-reel.mp4")], stage="Montage concatenation")
    print(f"Reel saved to {output / 'delta-force-reel.mp4'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--long-form", action="store_true", help="Keep all non-overlapping highlight cuts.")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("Choose a recording file.")
    metadata = json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0",
        "-show_entries","stream=width,height:format=duration","-of","json",str(source)], timeout=30))
    stream = metadata["streams"][0]
    duration = float(metadata["format"]["duration"])
    if stream["width"]*9 != stream["height"]*16 or duration < 4:
        raise ValueError("Use a 16:9 Delta Force recording at least four seconds long.")
    root = Path(__file__).resolve().parent

    kind = "Long Videos" if args.long_form else "Shorts"
    generated = datetime.now()
    output = (root.parent / "exports" / "Delta-Force" / kind
              / generated.strftime("%Y-%m-%d") / generated.strftime("%Y%m%d-%H%M%S-%f"))
    with media_worker():
        print(f"Scanning {source.name} locally", flush=True)
        candidates = detect(source, load_feed_templates(root))
        segments = len(candidates) if args.long_form else min(15, len(candidates))
        check_render_space(output, min(duration, segments * 4), copies=2)
        output.mkdir(parents=True)
        export(source, output, candidates, duration, long_form=args.long_form)


if __name__ == "__main__":
    main()
