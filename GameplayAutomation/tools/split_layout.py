"""Game-agnostic, brightness-independent split-screen layout detector with temporal hysteresis (0 LLM tokens)."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import subprocess

import cv2
import numpy as np

LAYOUT_HORIZONTAL = "horizontal_split"
LAYOUT_VERTICAL = "vertical_split"
LAYOUT_FULLSCREEN = "fullscreen"
SEAM_THRESHOLD = 1.8
DOMINANCE_RATIO = 1.5
SAMPLE_STEP_SEC = 0.5
MEDIAN_WINDOW = 5
MIN_RUN_SEC = 1.5
NUM_CHUNKS = 8
MIN_SUPPORT_CHUNKS = 6
MAX_COORD_DRIFT_PX = 2


def _seam_score_and_coord(gray: np.ndarray, *, axis: int, threshold: float) -> tuple[float, int | None]:
    """Return (seam_ratio, seam_coord) requiring >=6/8 midline chunks (>=75% span) to agree."""
    arr = gray if axis == 0 else gray.T
    h, w = arr.shape
    mid = h // 2
    if mid < 20 or h - mid < 20 or w < NUM_CHUNKS * 4:
        return 0.0, None

    chunk_w = w // NUM_CHUNKS
    best_ratio = 0.0
    best_coord: int | None = None

    for dy in range(-4, 5):
        y = mid + dy
        if y < 2 or y >= h - 2:
            continue
        supported = 0
        chunk_ratios = []
        for c in range(NUM_CHUNKS):
            x0 = c * chunk_w
            x1 = w if c == NUM_CHUNKS - 1 else (c + 1) * chunk_w
            top_base = np.abs(np.diff(arr[mid - 16:mid - 7, x0:x1], axis=0)).mean()
            bot_base = np.abs(np.diff(arr[mid + 7:mid + 16, x0:x1], axis=0)).mean()
            baseline = max(1.0, float((top_base + bot_base) / 2.0))

            d1 = float(np.abs(arr[y, x0:x1] - arr[y - 1, x0:x1]).mean())
            d2 = float(np.abs(arr[y + 1, x0:x1] - arr[y - 2, x0:x1]).mean())
            c_ratio = max(d1, d2) / baseline

            # Also count uniform dark divider bars inside this chunk.
            outer_mean = float((arr[mid - 16:mid - 8, x0:x1].mean() + arr[mid + 8:mid + 16, x0:x1].mean()) / 2.0)
            row_seg = arr[y, x0:x1]
            is_dark_bar = False
            if outer_mean > 12.0:
                dark_frac = float((row_seg < min(28.0, outer_mean * 0.45)).mean())
                if dark_frac >= 0.75 and float(row_seg.std()) < 18.0:
                    bar_strength = max(threshold, outer_mean / max(4.0, float(row_seg.mean()) + 1.0))
                    c_ratio = max(c_ratio, min(8.0, bar_strength))
                    is_dark_bar = True

            if c_ratio >= threshold or is_dark_bar:
                supported += 1
            chunk_ratios.append(c_ratio)

        if supported >= MIN_SUPPORT_CHUNKS:
            score = float(np.median(chunk_ratios))
            if score > best_ratio:
                best_ratio = score
                best_coord = y

    return round(best_ratio, 3), best_coord


def score_frame_layout(
    frame: np.ndarray,
    *,
    threshold: float = SEAM_THRESHOLD,
    dominance: float = DOMINANCE_RATIO,
) -> dict:
    """Classify a single frame as horizontal_split, vertical_split, or fullscreen."""
    if frame is None or frame.size == 0:
        return {"layout": LAYOUT_FULLSCREEN, "r_h": 0.0, "r_v": 0.0, "coord": None}
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    small = cv2.resize(gray, (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)

    r_h, c_h = _seam_score_and_coord(small, axis=0, threshold=threshold)
    r_v, c_v = _seam_score_and_coord(small, axis=1, threshold=threshold)

    if r_h >= threshold and r_h > dominance * r_v:
        return {"layout": LAYOUT_HORIZONTAL, "r_h": r_h, "r_v": r_v, "coord": c_h}
    if r_v >= threshold and r_v > dominance * r_h:
        return {"layout": LAYOUT_VERTICAL, "r_h": r_h, "r_v": r_v, "coord": c_v}
    return {"layout": LAYOUT_FULLSCREEN, "r_h": r_h, "r_v": r_v, "coord": None}


def filter_stationary_seams(
    scored_samples: list[tuple[float, str, int | None]],
    *,
    max_drift_px: int = MAX_COORD_DRIFT_PX,
) -> list[tuple[float, str]]:
    """Keep split classifications only when seam coordinate stays within ±max_drift_px of a neighbor."""
    n = len(scored_samples)
    out: list[tuple[float, str]] = []
    for i, (t, lbl, coord) in enumerate(scored_samples):
        if lbl == LAYOUT_FULLSCREEN or coord is None:
            out.append((t, LAYOUT_FULLSCREEN))
            continue
        stationary = False
        for j in (i - 1, i + 1):
            if 0 <= j < n and scored_samples[j][1] == lbl and scored_samples[j][2] is not None:
                if abs(coord - scored_samples[j][2]) <= max_drift_px:
                    stationary = True
                    break
        # Single isolated frame has no matching neighbor; defer to fullscreen unless corroborated.
        out.append((t, lbl if stationary else LAYOUT_FULLSCREEN))
    return out


def smooth_timeline(
    samples: list[tuple[float, str]],
    *,
    step_sec: float = SAMPLE_STEP_SEC,
    median_window: int = MEDIAN_WINDOW,
    min_run_sec: float = MIN_RUN_SEC,
    end_sec: float | None = None,
) -> list[dict]:
    """Apply categorical median smoothing and absorb runs shorter than min_run_sec."""
    if not samples:
        return []
    times = [float(t) for t, _ in samples]
    labels = [str(lbl) for _, lbl in samples]
    n = len(labels)
    half = max(0, int(median_window) // 2)

    smoothed = []
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        counts = Counter(labels[lo:hi])
        top_count = max(counts.values())
        winners = [k for k, v in counts.items() if v == top_count]
        if len(winners) == 1:
            smoothed.append(winners[0])
        elif labels[i] in winners:
            smoothed.append(labels[i])
        else:
            smoothed.append(LAYOUT_FULLSCREEN if LAYOUT_FULLSCREEN in winners else winners[0])

    runs: list[list] = []
    for i, lbl in enumerate(smoothed):
        seg_start = times[i]
        seg_end = times[i + 1] if i + 1 < n else (float(end_sec) if end_sec is not None else seg_start + step_sec)
        if runs and runs[-1][2] == lbl:
            runs[-1][1] = seg_end
        else:
            runs.append([seg_start, seg_end, lbl])

    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, (rs, re_t, _) in enumerate(runs):
            if re_t - rs >= min_run_sec - 1e-6:
                continue
            prev_dur = (runs[i - 1][1] - runs[i - 1][0]) if i > 0 else -1.0
            next_dur = (runs[i + 1][1] - runs[i + 1][0]) if i + 1 < len(runs) else -1.0
            target = i - 1 if prev_dur >= next_dur and i > 0 else i + 1
            if target < i:
                runs[target][1] = re_t
            else:
                runs[target][0] = rs
            runs.pop(i)
            changed = True
            break
        merged: list[list] = []
        for rs, re_t, lbl in runs:
            if merged and merged[-1][2] == lbl:
                merged[-1][1] = re_t
            else:
                merged.append([rs, re_t, lbl])
        runs = merged

    return [
        {"start": round(rs, 3), "end": round(re_t, 3), "layout": lbl}
        for rs, re_t, lbl in runs
        if re_t > rs
    ]


def detect_layout_timeline(
    video_path: Path | str,
    start_sec: float,
    end_sec: float,
    *,
    step_sec: float = SAMPLE_STEP_SEC,
    median_window: int = MEDIAN_WINDOW,
    min_run_sec: float = MIN_RUN_SEC,
    threshold: float = SEAM_THRESHOLD,
    dominance: float = DOMINANCE_RATIO,
    max_drift_px: int = MAX_COORD_DRIFT_PX,
) -> list[dict]:
    """Scan [start_sec, end_sec] every step_sec purely from video frames (game-agnostic)."""
    start_s, end_s = float(start_sec), float(end_sec)
    if end_s <= start_s:
        raise ValueError(f"Invalid window: {start_s}..{end_s}")

    fps = 1.0 / max(0.1, float(step_sec))
    raw = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-nostdin",
            "-ss", f"{start_s:.3f}", "-t", f"{end_s - start_s:.3f}",
            "-i", str(video_path),
            "-an", "-vf", f"fps={fps:.4f},scale=320:180",
            "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ],
        timeout=60,
    )
    frame_bytes = 320 * 180
    count = len(raw) // frame_bytes
    if count == 0:
        return [{"start": round(start_s, 3), "end": round(end_s, 3), "layout": LAYOUT_FULLSCREEN}]

    scored = []
    for idx in range(count):
        arr = np.frombuffer(raw, dtype=np.uint8, count=frame_bytes, offset=idx * frame_bytes).reshape(180, 320)
        res = score_frame_layout(arr, threshold=threshold, dominance=dominance)
        scored.append((start_s + idx * step_sec, res["layout"], res["coord"]))

    stationary = filter_stationary_seams(scored, max_drift_px=max_drift_px)
    return smooth_timeline(
        stationary,
        step_sec=step_sec,
        median_window=median_window,
        min_run_sec=min_run_sec,
        end_sec=end_s,
    )


def expand_cuts_by_layout(cuts: list[dict]) -> list[dict]:
    """Split each cut into contiguous layout sub-segments using detect_layout_timeline()."""
    expanded = []
    for cut in cuts:
        if cut.get("layout") in {LAYOUT_HORIZONTAL, LAYOUT_VERTICAL, LAYOUT_FULLSCREEN}:
            expanded.append(dict(cut))
            continue
        timeline = detect_layout_timeline(cut["path"], cut["start"], cut["end"])
        for seg in timeline:
            sub = dict(cut, start=seg["start"], end=seg["end"], layout=seg["layout"])
            sub.pop("stack", None)
            expanded.append(sub)
    return expanded
