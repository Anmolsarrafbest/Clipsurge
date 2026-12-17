"""Remove recognized non-gameplay screens before publishing Delta Force recordings."""
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from auto_highlights import arrow_filter
from clipsurge.game_signals import visible_text
from clipsurge.workload import check_render_space, encode_video, watched_ffmpeg


STEP = 2
NON_GAMEPLAY = re.compile(
    r"\b(?:preparing resource update|loading resources|checking for updates|"
    r"start matchmaking|cancel matchmaking|searching for match|all sectors fallen)\b", re.I
)
STORE_TABS = re.compile(r"\b(?:top pick|research|quantum key|exclusive)\b", re.I)
LOBBY_TABS = re.compile(r"\b(?:loadouts|operators|vehicles|armory)\b", re.I)
LOADING_PERCENT = re.compile(r"\d{1,3}(?:\.\d+)?\s*%")


def non_gameplay(top, bottom, progress):
    header = " ".join(top)
    return (bool(NON_GAMEPLAY.search(header + " " + " ".join(bottom)))
            or len({match.lower() for match in STORE_TABS.findall(header)}) >= 2
            or len({match.lower() for match in LOBBY_TABS.findall(header)}) >= 3
            or any(LOADING_PERCENT.fullmatch(text) for text in progress))


def gameplay_spans(samples, duration):
    """Cut sustained detections halfway between adjacent gameplay and menu samples."""
    spans = []
    start = 0.0
    index = 0
    while index < len(samples):
        if not samples[index]:
            index += 1
            continue
        first = index
        while index < len(samples) and samples[index]:
            index += 1
        if index - first < 2:
            continue
        cut_start = max(0, first * STEP - STEP / 2)
        cut_end = duration if index == len(samples) else min(duration, index * STEP - STEP / 2)
        if cut_start > start:
            spans.append((start, cut_start))
        start = cut_end
    if start < duration:
        spans.append((start, duration))
    return spans


def scan_gameplay(source, duration):
    from rapidocr_onnxruntime import RapidOCR

    width, height = 960, 540
    ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    samples = []
    command = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "4", "-i", str(source),
               "-an", "-vf", f"fps=1/{STEP}:start_time=0,scale={width}:{height},format=bgr24",
               "-threads", "1", "-f", "rawvideo", "-"]
    with watched_ffmpeg(command, "Delta Force long-form screen scan") as (decoder, advance):
        while data := decoder.stdout.read(width * height * 3):
            advance()
            if len(data) != width * height * 3:
                raise RuntimeError("Incomplete frame during Delta Force screen scan.")
            frame = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)
            samples.append(screen_is_non_gameplay(frame, ocr))
            if len(samples) % (60 // STEP) == 0:
                print(f"Checked {len(samples) * STEP // 60} minute(s) for menus and loading screens.", flush=True)
        if decoder.wait() or not samples:
            raise RuntimeError("Could not scan the Delta Force recording for non-gameplay screens.")
    return gameplay_spans(samples, duration)


def screen_is_non_gameplay(frame, ocr):
    # Use game UI cues. Seasonal character and splash artwork can change.
    # The resource loader draws a bright green bar flush with the bottom edge.
    blue, green, red = np.moveaxis(frame[-8:].astype(np.int16), -1, 0)
    green_bar = ((green > 150) & (green > red + 70) & (green > blue + 30)).mean(axis=1).max() > .45
    if green_bar:
        return True
    top, _ = ocr(frame[:150])
    bottom, _ = ocr(frame[460:])
    progress = [
        row for row in bottom or [] if np.mean(np.asarray(row[0])[:, 0]) >= frame.shape[1] * .87
    ]
    return non_gameplay(visible_text(top, .72), visible_text(bottom, .72), visible_text(progress, .8))


def export_gameplay(source, destination, duration, has_audio):
    spans = scan_gameplay(source, duration)
    if not spans:
        raise ValueError("No gameplay remaining after removing non-gameplay screens.")
    if spans == [(0.0, duration)]:
        print("No sustained loading or menu screens detected in the full recording.", flush=True)
        return source

    print(f"Keeping {len(spans)} gameplay segment(s) after removing loading and menu screens.", flush=True)
    check_render_space(destination, sum(end - start for start, end in spans), copies=2)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as folder:
        work = Path(folder)
        entries = []
        transition = arrow_filter(work, 1920, 1080)
        for index, (start, end) in enumerate(spans):
            name = f"gameplay-{index:03d}.mp4"
            filters = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30"
            audio = ["-map", "0:a:0", "-c:a", "aac", "-ar", "48000", "-ac", "2"] if has_audio else ["-an"]
            if index:
                filters += transition
                if has_audio:
                    audio += ["-af", "afade=t=in:d=0.12"]
            encode_video([
                "ffmpeg", "-v", "error", "-nostdin", "-ss", str(start), "-i", str(source),
                "-t", str(end - start), "-map", "0:v:0", "-vf", filters, *audio,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", name,
            ], cwd=work, stage=f"Delta Force gameplay segment {index + 1}/{len(spans)}")
            entries.append(f"file '{name}'\n")
        (work / "gameplay.ffconcat").write_text("".join(entries), encoding="ascii")
        final = work / "gameplay-only.mp4"
        encode_video(["ffmpeg", "-v", "error", "-nostdin", "-f", "concat", "-safe", "1",
                      "-i", "gameplay.ffconcat", "-c", "copy", "-movflags", "+faststart", final.name],
                     cwd=work, stage="Joining Delta Force gameplay")
        final.replace(destination)
    return destination
