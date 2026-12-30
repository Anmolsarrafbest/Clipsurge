"""Detect loading/waiting screens between matches in long-form recordings and stitch gameplay
segments with clean FFmpeg xfade transitions and match title cards (zero external assets required)."""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import numpy as np


DEFAULT_TRANSITION = "fadeblack"
DEFAULT_TRANSITION_SEC = 0.75
DEFAULT_TITLE_SEC = 2.5
DEFAULT_SAMPLE_STEP = 2.0
DEFAULT_MIN_LOADING_SEC = 6.0
DEFAULT_MIN_SEGMENT_SEC = 15.0


def _esc_drawtext(text: str) -> str:
    """Escape text safely for FFmpeg drawtext filter."""
    s = str(text or "")
    s = s.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%")
    return s


def classify_loading_frames(
    frames: np.ndarray,
    *,
    dark_luma: float = 18.0,
    dark_std: float = 16.0,
    static_diff: float = 1.8,
) -> list[bool]:
    """Flag potential loading/waiting/lobby frames from downscaled grayscale (N, H, W) uint8 array."""
    if frames.ndim != 3 or len(frames) == 0:
        return []
    flags: list[bool] = []
    prev = None
    for i in range(len(frames)):
        f = frames[i].astype(np.float32)
        mean_l = float(np.mean(f))
        std_l = float(np.std(f))
        is_dark = mean_l < dark_luma and std_l < dark_std
        is_static = False
        if prev is not None:
            diff = float(np.mean(np.abs(f - prev)))
            is_static = diff < static_diff
        flags.append(bool(is_dark or is_static))
        prev = f
    return flags


def spans_from_flags(
    flags: list[bool],
    start_s: float,
    end_s: float,
    *,
    sample_step: float = DEFAULT_SAMPLE_STEP,
    min_loading_sec: float = DEFAULT_MIN_LOADING_SEC,
) -> list[tuple[float, float]]:
    """Merge consecutive True flags into [start, end] loading spans >= min_loading_sec."""
    if not flags or end_s <= start_s:
        return []
    spans: list[tuple[float, float]] = []
    i = 0
    n = len(flags)
    while i < n:
        if not flags[i]:
            i += 1
            continue
        first = i
        while i < n and flags[i]:
            i += 1
        a = max(start_s, start_s + first * sample_step - sample_step * 0.5)
        b = min(end_s, start_s + i * sample_step - sample_step * 0.5)
        if b - a >= min_loading_sec:
            spans.append((round(a, 3), round(b, 3)))
    return spans


def detect_loading_spans(
    video: Path | str,
    start_s: float,
    end_s: float,
    *,
    sample_step: float = DEFAULT_SAMPLE_STEP,
    min_loading_sec: float = DEFAULT_MIN_LOADING_SEC,
    width: int = 320,
    height: int = 180,
) -> list[tuple[float, float]]:
    """Fast visual scan for sustained dark/static loading & matchmaking waits inside [start_s, end_s]."""
    src = Path(video)
    dur = float(end_s) - float(start_s)
    if not src.is_file() or dur < max(min_loading_sec, 10.0):
        return []
    frame_bytes = width * height
    cmd = [
        "ffmpeg", "-v", "error", "-nostdin",
        "-ss", f"{float(start_s):.3f}", "-t", f"{dur:.3f}",
        "-i", str(src), "-an",
        "-vf", f"fps=1/{sample_step},scale={width}:{height},format=gray",
        "-f", "rawvideo", "-",
    ]
    try:
        raw = subprocess.check_output(cmd, timeout=600)
    except Exception:
        return []
    count = len(raw) // frame_bytes
    if count < 3:
        return []
    frames = np.frombuffer(raw[: count * frame_bytes], dtype=np.uint8).reshape(count, height, width)
    flags = classify_loading_frames(frames)
    return spans_from_flags(flags, float(start_s), float(end_s), sample_step=sample_step, min_loading_sec=min_loading_sec)


def gameplay_segments(
    start_s: float,
    end_s: float,
    loading_spans: list[tuple[float, float]],
    *,
    min_segment_sec: float = DEFAULT_MIN_SEGMENT_SEC,
) -> list[tuple[float, float]]:
    """Subtract loading spans from [start_s, end_s] and drop tiny fragments < min_segment_sec."""
    cur = float(start_s)
    end_f = float(end_s)
    segs: list[tuple[float, float]] = []
    for a, b in sorted(loading_spans or ()):
        a = max(cur, min(end_f, float(a)))
        b = max(a, min(end_f, float(b)))
        if a - cur >= min_segment_sec:
            segs.append((round(cur, 3), round(a, 3)))
        cur = max(cur, b)
    if end_f - cur >= min_segment_sec:
        segs.append((round(cur, 3), round(end_f, 3)))
    if not segs and end_f > float(start_s):
        return [(round(float(start_s), 3), round(end_f, 3))]
    return segs


def expected_output_duration(
    segments: list[tuple[float, float]],
    *,
    transition_sec: float = DEFAULT_TRANSITION_SEC,
) -> float:
    """Compute final stitched duration after subtracting xfade overlaps."""
    if not segments:
        return 0.0
    total = sum(max(0.0, b - a) for a, b in segments)
    if len(segments) > 1:
        total -= (len(segments) - 1) * float(transition_sec)
    return round(max(0.1, total), 3)


def remap_beep_spans(
    beep_spans: list[tuple[float, float]],
    episode_start_s: float,
    segments: list[tuple[float, float]],
    *,
    transition_sec: float = DEFAULT_TRANSITION_SEC,
) -> list[tuple[float, float]]:
    """Map episode-relative beep spans onto the shortened multi-segment output timeline."""
    if not beep_spans or not segments:
        return []
    out: list[tuple[float, float]] = []
    cursor = 0.0
    for idx, (sa, sb) in enumerate(segments):
        seg_start = sa - episode_start_s
        seg_end = sb - episode_start_s
        for ba, bb in beep_spans:
            lo = max(ba, seg_start)
            hi = min(bb, seg_end)
            if hi > lo:
                out.append((round(cursor + (lo - seg_start), 3), round(cursor + (hi - seg_start), 3)))
        cursor += (sb - sa) - (transition_sec if idx < len(segments) - 1 else 0.0)
    return out


def build_match_transition_filtergraph(
    segments: list[tuple[float, float]],
    episode_start_s: float,
    audio_count: int,
    beep_spans: list[tuple[float, float]] = (),
    *,
    match_titles: list[str] | None = None,
    transition: str = DEFAULT_TRANSITION,
    transition_sec: float = DEFAULT_TRANSITION_SEC,
    title_sec: float = DEFAULT_TITLE_SEC,
) -> tuple[str, float]:
    """Build FFmpeg filter_complex stitching gameplay segments with xfade + acrossfade + match title cards.

    Returns (filter_complex_string, expected_duration_seconds).
    """
    if len(segments) < 2:
        raise ValueError("Use standard single-segment filtergraph when len(segments) < 2")

    parts: list[str] = []
    t_dur = min(float(transition_sec), min((b - a) for a, b in segments) * 0.25)
    titles = match_titles or [f"Match {i + 1}" for i in range(len(segments))]

    for i, (sa, sb) in enumerate(segments):
        rel_a = max(0.0, sa - episode_start_s)
        rel_b = max(rel_a + 0.1, sb - episode_start_s)
        seg_len = rel_b - rel_a
        vchain = f"[0:v:0]trim=start={rel_a:.3f}:end={rel_b:.3f},setpts=PTS-STARTPTS"
        # Show clean match title card on the opening of Match 2+ (and Match 1 if custom title given)
        if i > 0 or (match_titles and titles[0]):
            label = _esc_drawtext(titles[i] if i < len(titles) else f"Match {i + 1}")
            show_end = min(seg_len, float(title_sec))
            vchain += (
                f",drawtext=text='{label}':fontcolor=white:fontsize=54:"
                f"box=1:boxcolor=0x0D1422@0.78:boxborderw=18:"
                f"x=(w-text_w)/2:y=92:enable='between(t,0.15,{show_end:.2f})'"
            )
        parts.append(f"{vchain}[vm{i}]")

        if audio_count <= 1:
            parts.append(
                f"[0:a:0]atrim=start={rel_a:.3f}:end={rel_b:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=48000,aformat=channel_layouts=stereo[am{i}]"
            )
        else:
            alabels = ""
            for j in range(audio_count):
                parts.append(
                    f"[0:a:{j}]atrim=start={rel_a:.3f}:end={rel_b:.3f},asetpts=PTS-STARTPTS,"
                    f"aresample=48000,aformat=channel_layouts=stereo[am{i}_{j}]"
                )
                alabels += f"[am{i}_{j}]"
            parts.append(f"{alabels}amix=inputs={audio_count}:duration=first:normalize=0[am{i}]")

    # Chain xfade (video) + acrossfade (audio) between matches
    cur_v = "vm0"
    cur_a = "am0"
    offset = segments[0][1] - segments[0][0]
    for i in range(1, len(segments)):
        xf_offset = max(0.0, offset - t_dur)
        nxt_v = f"xv{i}"
        nxt_a = f"xa{i}"
        parts.append(
            f"[{cur_v}][vm{i}]xfade=transition={transition}:duration={t_dur:.3f}:offset={xf_offset:.3f}[{nxt_v}]"
        )
        parts.append(
            f"[{cur_a}][am{i}]acrossfade=d={t_dur:.3f}:c1=tri:c2=tri[{nxt_a}]"
        )
        cur_v = nxt_v
        cur_a = nxt_a
        offset = xf_offset + (segments[i][1] - segments[i][0])

    total_dur = round(max(0.1, offset), 3)
    remapped = remap_beep_spans(list(beep_spans), episode_start_s, segments, transition_sec=t_dur)
    if remapped:
        enable_expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in remapped)
        parts.append(f"[{cur_a}]volume=0:enable='{enable_expr}'[muted]")
        parts.append(
            f"sine=frequency=1000:duration={total_dur:.3f}:sample_rate=48000,"
            f"aformat=channel_layouts=stereo,volume=-14dB,volume=0:enable='not({enable_expr})'[beeps]"
        )
        parts.append("[muted][beeps]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=0:latency=1[aout]")
    else:
        parts.append(f"[{cur_a}]alimiter=limit=0.95:level=0:latency=1[aout]")

    parts.append(f"[{cur_v}]format=yuv420p[vout]")
    return ";".join(parts), total_dur
