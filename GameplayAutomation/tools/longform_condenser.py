"""Phase 2: Deterministic long-form condenser, watchability quality gate (PUBLISH vs HOLD),
natural scene-break episode splitter, and drift-free VFR-safe mastered episode renderer.

Zero extra LLM calls: reuses Phase 1 1-Hz signals (moment_discovery.py), conservative
dead_runs (clipsurge_edit.py), Stage-0 audio intake (audio_intake.py), and Stage-1
vocal leveling / -14 LUFS mastering constants (audio_cleanup.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from contextlib import nullcontext
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import numpy as np

_TOOLS = Path(__file__).resolve().parent
_GA = _TOOLS.parent
_ROOT = _GA.parent
for _p in (_ROOT, _GA, _TOOLS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from clipsurge import env_config

if __package__:
    from . import audio_cleanup, audio_intake, clipsurge_edit, moment_discovery
else:
    import audio_cleanup, audio_intake, clipsurge_edit, moment_discovery

DEFAULT_TMP_DIR = _ROOT / "data" / "cache" / "tmp"
LONGFORM_LOUDNORM = "loudnorm=I=-14:TP=-1.0:LRA=11"
MIN_RENDER_FREE_BYTES = 6 * 1024 * 1024 * 1024  # 6 GiB preflight guard


# ---------------------------------------------------------------------------
# A. Story-game classification & array helpers
# ---------------------------------------------------------------------------
def is_story_game(game: str | None, story_games: list[str] | tuple[str, ...] | None = None) -> bool:
    """Case-insensitive substring match against LONGFORM_STORY_GAMES (default: Far Cry 5, A Way Out)."""
    name = str(game or "").strip().casefold()
    if not name:
        return False
    allowed = env_config.longform_story_games() if story_games is None else list(story_games)
    return any(tok.strip().casefold() in name for tok in allowed if tok and tok.strip())


def _as_bool_1d(arr, n: int) -> np.ndarray:
    if arr is None:
        return np.zeros(n, dtype=bool)
    a = np.asarray(arr).ravel()
    out = np.zeros(n, dtype=bool)
    k = min(n, a.size)
    if k > 0:
        out[:k] = a[:k].astype(bool)
    return out


def _as_float_1d(arr, n: int) -> np.ndarray:
    if arr is None:
        return np.zeros(n, dtype=np.float32)
    a = np.asarray(arr, dtype=np.float32).ravel()
    out = np.zeros(n, dtype=np.float32)
    k = min(n, a.size)
    if k > 0:
        out[:k] = a[:k]
    return out


def _normalize_word_bounds(word_bounds) -> list[tuple[float, float]]:
    """Accept [(t0, t1), ...], [(idx, t0, t1, w), ...], or dicts with start/end."""
    out: list[tuple[float, float]] = []
    for item in word_bounds or ():
        if isinstance(item, dict):
            s = item.get("start", item.get("t0"))
            e = item.get("end", item.get("t1"))
        elif isinstance(item, (list, tuple)):
            if len(item) >= 3 and isinstance(item[0], int) and not isinstance(item[1], (bool, str)):
                s, e = item[1], item[2]
            elif len(item) >= 2:
                s, e = item[0], item[1]
            else:
                continue
        else:
            continue
        if s is None or e is None:
            continue
        a, b = float(s), float(e)
        if b > a:
            out.append((a, b))
    out.sort()
    return out


def dead_mask_from_runs(runs: list[dict] | None, n_sec: int, *, kinds=("black", "static")) -> np.ndarray:
    """Convert clipsurge_edit.dead_runs() output into a 1-Hz boolean mask (black + static menus)."""
    mask = np.zeros(max(0, int(n_sec)), dtype=bool)
    kind_set = {str(k).lower() for k in kinds}
    for run in runs or ():
        if not isinstance(run, dict):
            continue
        if str(run.get("kind") or "").lower() not in kind_set:
            continue
        a = max(0, int(np.floor(float(run.get("start", 0.0)))))
        b = min(mask.size, int(np.ceil(float(run.get("end", 0.0)))))
        if b > a:
            mask[a:b] = True
    return mask


def _snap_span_to_words(
    a: float,
    b: float,
    bounds: list[tuple[float, float]],
    total_dur: float,
) -> tuple[float, float]:
    """Expand boundaries gently if they land strictly inside a spoken word."""
    sa, sb = float(a), float(b)
    for w0, w1 in bounds:
        if w0 < sa < w1:
            sa = w0
        if w0 < sb < w1:
            sb = w1
    return (round(max(0.0, sa), 3), round(min(total_dur, sb), 3))


# ---------------------------------------------------------------------------
# B. Dead-air & menu condenser
# ---------------------------------------------------------------------------
def keep_segments(
    action,
    mic_speech,
    excited=None,
    story_speech=None,
    dead=None,
    *,
    story_game: bool | None = None,
    action_threshold: float | None = None,
    min_skip_gap: int | None = None,
    min_keep_span: int | None = None,
    pad: int = 2,
    word_bounds=None,
    total_duration: float | None = None,
) -> list[tuple[float, float]]:
    """Return condensed [(start_s, end_s), ...] spans from 1-Hz signals.

    Rules:
    - keep = (action >= threshold) | mic_speech | story_speech (forced False when story_game=False)
    - keep &= ~(dead & ~excited)  (protects screaming/action reactions over menus/downed screens)
    - Expand kept seconds by `pad` on both sides, merge gaps < min_skip_gap (8s),
      drop isolated spans < min_keep_span (4s), then gently snap to Whisper word bounds.
    """
    act = np.asarray(action, dtype=np.float32).ravel()
    n = act.size
    if n == 0:
        return []
    thr = env_config.longform_action_threshold() if action_threshold is None else float(action_threshold)
    skip_gap = env_config.longform_min_skip_gap() if min_skip_gap is None else int(min_skip_gap)
    min_span = env_config.longform_min_keep_span() if min_keep_span is None else int(min_keep_span)
    pad_s = max(0, int(pad))
    dur_cap = float(n) if total_duration is None else float(total_duration)

    mic_b = _as_bool_1d(mic_speech, n)
    if story_game is False:
        story_b = np.zeros(n, dtype=bool)
    else:
        story_b = _as_bool_1d(story_speech, n)
    dead_b = _as_bool_1d(dead, n)
    if excited is None:
        exc_b = act >= 0.7
    else:
        exc_b = _as_bool_1d(excited, n)

    keep = (act >= thr) | mic_b | story_b
    keep &= ~(dead_b & ~exc_b)

    idx = np.where(keep)[0]
    if idx.size == 0:
        return []

    raw_spans: list[tuple[float, float]] = []
    for t in idx:
        a = max(0.0, float(int(t) - pad_s))
        b = min(dur_cap, float(int(t) + 1 + pad_s))
        if raw_spans and a <= raw_spans[-1][1]:
            raw_spans[-1] = (raw_spans[-1][0], max(raw_spans[-1][1], b))
        else:
            raw_spans.append((a, b))

    # Merge spans separated by gaps strictly shorter than min_skip_gap.
    merged: list[tuple[float, float]] = [raw_spans[0]]
    for a, b in raw_spans[1:]:
        if a - merged[-1][1] < float(skip_gap):
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))

    # Drop tiny isolated blips shorter than min_keep_span.
    kept = [(a, b) for a, b in merged if (b - a) + 1e-6 >= float(min_span)]
    if not kept:
        return []

    wb = _normalize_word_bounds(word_bounds)
    if wb:
        snapped = [_snap_span_to_words(a, b, wb, dur_cap) for a, b in kept]
        snapped.sort()
        final: list[tuple[float, float]] = [snapped[0]]
        for a, b in snapped[1:]:
            if a <= final[-1][1]:
                final[-1] = (final[-1][0], max(final[-1][1], b))
            else:
                final.append((a, b))
        return final
    return [(round(a, 3), round(b, 3)) for a, b in kept]


# ---------------------------------------------------------------------------
# C. Recording watchability gate (PUBLISH vs HOLD)
# ---------------------------------------------------------------------------
def _point_in_segments(ts: float, segs: list[tuple[float, float]]) -> bool:
    return any(a <= ts <= b for a, b in segs)


def evaluate_watchability(
    segs: list[tuple[float, float]],
    raw_seconds: float,
    candidates: list[dict] | None,
    *,
    story_game: bool = False,
    min_minutes: float | None = None,
    min_density: float | None = None,
    moment_threshold: float | None = None,
    triage_results: list[dict] | None = None,
    triage_min_score: int = 6,
    require_triage: bool = False,
) -> dict:
    """Gate condensed long-form output as PUBLISH vs HOLD without blocking Shorts.

    When Phase 1 triage scores exist, counts triage_score >= 6 moments inside kept spans;
    otherwise falls back to local_score >= MOMENT_SCORE_THRESHOLD.
    """
    min_min = env_config.longform_min_minutes() if min_minutes is None else float(min_minutes)
    min_dens = env_config.longform_min_density() if min_density is None else float(min_density)
    m_thr = env_config.moment_score_threshold() if moment_threshold is None else float(moment_threshold)

    raw_sec = max(0.0, float(raw_seconds))
    kept_sec = sum(max(0.0, float(b) - float(a)) for a, b in (segs or ()))
    minutes = kept_sec / 60.0
    raw_minutes = raw_sec / 60.0
    cut_pct = ((raw_sec - kept_sec) / raw_sec * 100.0) if raw_sec > 0 else 100.0
    cut_pct = max(0.0, min(100.0, cut_pct))

    triage_by_id = {}
    for tr in triage_results or ():
        if isinstance(tr, dict) and tr.get("id") is not None and tr.get("score") is not None:
            try:
                triage_by_id[str(tr["id"])] = float(tr["score"])
            except (TypeError, ValueError):
                pass
    has_triage = require_triage or bool(triage_by_id) or any(
        isinstance(c, dict) and c.get("triage_score") is not None for c in (candidates or ())
    )

    hot = 0
    missing = 0
    for c in candidates or ():
        if not isinstance(c, dict):
            continue
        if has_triage:
            t_sc = c.get("triage_score")
            if t_sc is None and c.get("id") is not None:
                t_sc = triage_by_id.get(str(c["id"]))
            if t_sc is None:
                missing += 1
                continue
            if float(t_sc) < float(triage_min_score):
                continue
        else:
            sc = float(c.get("local_score", c.get("total_score", c.get("score", 0.0))))
            if sc < m_thr:
                continue
        if c.get("peak_sec") is not None:
            pt = float(c["peak_sec"])
        elif c.get("start") is not None and c.get("end") is not None:
            pt = 0.5 * (float(c["start"]) + float(c["end"]))
        else:
            continue
        if _point_in_segments(pt, segs):
            hot += 1

    density = (10.0 * hot / minutes) if minutes > 0 else 0.0
    enough_len = minutes >= min_min
    enough_action = bool(story_game) or density >= min_dens
    publish = enough_len and enough_action

    if publish:
        if story_game and density < min_dens:
            reason = f"story game >= {min_min:.1f} min ({minutes:.1f} min kept, {hot} hot moment(s))"
        else:
            reason = f"{minutes:.1f} min kept, {density:.2f} hot moments/10m (>= {min_dens:.1f})"
    elif not enough_len:
        reason = f"only {minutes:.1f} min kept (< {min_min:.1f} min minimum)"
    else:
        reason = f"low action density {density:.2f} moments/10m (< {min_dens:.1f} required for non-story game)"

    deferred = require_triage and missing and not story_game and enough_len and not enough_action
    if deferred:
        reason = f"Awaiting {missing} triage decision(s)"
    return {
        "decision": "DEFER" if deferred else ("PUBLISH" if publish else "HOLD"),
        "missing_triage": missing,
        "minutes": round(minutes, 2),
        "raw_minutes": round(raw_minutes, 2),
        "cut_pct": round(cut_pct, 1),
        "moments_per_10min": round(density, 2),
        "hot_moments": int(hot),
        "hot_source": "triage" if has_triage else "local",
        "story_game": bool(story_game),
        "reason": reason,
    }


def format_hold_log(filename: str, verdict: dict, *, grace_days: int | None = None) -> str:
    days = env_config.longform_hold_grace_days(0) if grace_days is None else int(grace_days)
    tail = (
        "raw kept until manually deleted or promoted."
        if days <= 0
        else f"raw kept for {days} days unless promoted."
    )
    return (
        f"[longform] HOLD {filename} "
        f"({verdict['minutes']:.1f} min kept / {verdict['cut_pct']:.1f}% cut, "
        f"{verdict['moments_per_10min']:.2f} moments/10m) — "
        f"skipping long-form upload; {tail}"
    )


# ---------------------------------------------------------------------------
# D. Natural scene-break episode splitter (with no-gap edge-case guard)
# ---------------------------------------------------------------------------
def _seg_list_duration(segs: list[tuple[float, float]]) -> float:
    return sum(max(0.0, float(b) - float(a)) for a, b in segs)


def _pick_intrasegment_cut(
    sa: float,
    sb: float,
    target_t: float,
    lo_t: float,
    *,
    energy=None,
    speech=None,
    word_bounds: list[tuple[float, float]] = (),
) -> float:
    """Pick the lowest-energy non-speech second in [lo_t, target_t], avoiding mid-word splits."""
    min_cut = max(sa + 1.0, float(lo_t))
    max_cut = min(sb - 1.0, float(target_t))
    if max_cut <= min_cut:
        cut = max(sa + 0.5, min(sb - 0.5, float(target_t)))
    else:
        t_start = int(np.floor(min_cut))
        t_end = int(np.ceil(max_cut))
        best = None
        for sec in range(max(0, t_start), t_end + 1):
            ts = float(sec)
            if not (min_cut <= ts <= max_cut):
                continue
            in_word = any(w0 < ts < w1 for w0, w1 in word_bounds)
            is_sp = False
            if speech is not None and sec < len(speech):
                is_sp = bool(speech[sec])
            en = float(energy[sec]) if (energy is not None and sec < len(energy)) else 0.0
            # Prioritize: non-word -> non-speech -> lowest energy -> closer to target_t
            score = (1 if in_word else 0, 1 if is_sp else 0, en, abs(max_cut - ts))
            if best is None or score < best[0]:
                best = (score, ts)
        cut = best[1] if best is not None else max_cut
    for w0, w1 in word_bounds:
        if w0 < cut < w1:
            if w0 >= sa + 1.0:
                cut = w0
            elif w1 <= sb - 1.0:
                cut = w1
            break
    return round(float(cut), 3)


def _split_at_condensed_target(
    segs: list[tuple[float, float]],
    target_sec: float,
    *,
    lo_window: float,
    hi_window: float,
    energy=None,
    speech=None,
    word_bounds: list[tuple[float, float]] = (),
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Split a segment list into (left, right) preferring the largest gap inside [lo_window, hi_window]."""
    acc = 0.0
    gap_choices: list[tuple[float, float, int]] = []
    mid = 0.5 * (lo_window + hi_window)
    for i in range(len(segs) - 1):
        acc += segs[i][1] - segs[i][0]
        if lo_window <= acc <= hi_window:
            gap = segs[i + 1][0] - segs[i][1]
            gap_choices.append((gap, -abs(acc - mid), i))
    if gap_choices:
        _, _, best_i = max(gap_choices)
        return list(segs[:best_i + 1]), list(segs[best_i + 1:])

    # No-gap edge-case guard: split the segment spanning target_sec cleanly.
    acc = 0.0
    for i, (sa, sb) in enumerate(segs):
        sd = sb - sa
        if acc + sd >= target_sec:
            lo_in_seg = sa + max(1.0, lo_window - acc) if lo_window > acc else sa + 1.0
            hi_in_seg = sa + min(sd - 1.0, max(1.0, target_sec - acc))
            cut = _pick_intrasegment_cut(
                sa, sb, hi_in_seg, lo_in_seg,
                energy=energy, speech=speech, word_bounds=word_bounds,
            )
            # Guarantee strict forward progress and never emit an empty half.
            if cut <= sa or cut >= sb:
                cut = round(sa + min(sd - 0.5, max(0.5, target_sec - acc)), 3)
            left = list(segs[:i]) + [(sa, cut)]
            right = [(cut, sb)] + list(segs[i + 1:])
            return left, right
        acc += sd

    # Fallback (should not happen when total > target_sec).
    half = max(1, len(segs) // 2)
    return list(segs[:half]), list(segs[half:])


def split_episodes(
    segs: list[tuple[float, float]],
    *,
    min_sec: float | None = None,
    max_sec: float | None = None,
    energy=None,
    speech=None,
    word_bounds=None,
) -> list[list[tuple[float, float]]]:
    """Split condensed segments into natural scene-break 15-30 min episodes."""
    clean = [(round(float(a), 3), round(float(b), 3)) for a, b in (segs or ()) if float(b) > float(a)]
    if not clean:
        return []
    lo = float(env_config.longform_episode_min_seconds() if min_sec is None else min_sec)
    hi = float(env_config.longform_episode_max_seconds() if max_sec is None else max_sec)
    if hi < lo:
        lo, hi = hi, lo
    wb = _normalize_word_bounds(word_bounds)

    episodes: list[list[tuple[float, float]]] = []
    rest = clean
    while rest:
        total = _seg_list_duration(rest)
        if total <= hi + 1e-6:
            episodes.append(rest)
            break
        upper = min(hi, total - lo)
        if upper < lo:
            raise ValueError("Cannot satisfy episode duration limits")
        left, right = _split_at_condensed_target(
            rest, upper, lo_window=lo, hi_window=upper,
            energy=energy, speech=speech, word_bounds=wb,
        )
        if not left or not right:
            episodes.append(rest)
            break
        episodes.append(left)
        rest = right

    if len(episodes) > 1 and any(not lo-1e-6 <= _seg_list_duration(ep) <= hi+1e-6 for ep in episodes):
        raise ValueError("No valid episode cut within duration limits")
    return episodes


# ---------------------------------------------------------------------------
# E. Signal extraction (reuses Phase 1 moment_discovery + clipsurge_edit)
# ---------------------------------------------------------------------------
def _probe_video(source: Path) -> tuple[float, int]:
    import json
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(source)],
        timeout=30,
    ))
    dur = float((info.get("format") or {}).get("duration") or 0.0)
    ac = sum(1 for s in info.get("streams", []) if s.get("codec_type") == "audio")
    return dur, ac


def _read_pcm_16k(source: Path, stream_idx: int, duration_s: float) -> np.ndarray:
    """Extract one audio stream to 16 kHz mono float32 PCM via a temporary scratch WAV on E:."""
    DEFAULT_TMP_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DEFAULT_TMP_DIR, prefix="cs-lf-sig-") as td:
        wav = Path(td) / "a.wav"
        cmd = [
            "ffmpeg", "-v", "error", "-y", "-nostdin",
            "-i", str(source), "-map", f"0:a:{int(stream_idx)}",
            "-af", "aresample=async=1:first_pts=0",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(wav),
        ]
        if duration_s > 0:
            cmd[cmd.index("-i"):cmd.index("-i")] = ["-t", f"{duration_s:.3f}"]
        proc = subprocess.run(cmd, capture_output=True, timeout=600)
        if proc.returncode != 0 or not wav.is_file():
            return np.zeros(0, dtype=np.float32)
        import wave
        with wave.open(str(wav), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def extract_recording_signals(
    video_path: Path | str,
    *,
    game: str = "",
    has_mic: bool | None = None,
    killfeed_roi=None,
    chunk_sec: float = 300.0,
    cache_dir: Path | None = None,
    force: bool = False,
) -> dict:
    """Reuse Phase 1's 5-min chunked extractor & shared .npz cache (zero double decode)."""
    shared = moment_discovery.extract_or_load_signals(
        video_path,
        has_mic=has_mic,
        killfeed_roi=killfeed_roi,
        chunk_sec=chunk_sec,
        cache_dir=cache_dir,
        force=force,
    )
    n = max(1, len(shared["action"]))
    story = is_story_game(game)
    friend_bool = _as_bool_1d(shared["friend_speech"], n)
    dead = dead_mask_from_runs(shared.get("dead_runs") or [], n, kinds=("black", "static"))
    return {
        "total_duration": float(shared["total_duration"]),
        "audio_count": int(shared["audio_count"]),
        "has_mic": bool(shared["has_mic"]),
        "story_game": story,
        "action": shared["action"],
        "mic_speech": _as_bool_1d(shared["mic_speech"], n),
        "story_speech": friend_bool if story else np.zeros(n, dtype=bool),
        "friend_speech": friend_bool,
        "excited": _as_bool_1d(shared["excited"], n),
        "dead": dead,
        "energy": _as_float_1d(shared["energy"], n),
        "scores": shared["scores"],
        "channels": shared["channels"],
        "candidates": shared["candidates"],
        "dead_runs": shared.get("dead_runs") or [],
        "cache_hit": bool(shared.get("cache_hit", False)),
    }


# ---------------------------------------------------------------------------
# F. Drift-free, VFR-safe, mastered episode renderer
# ---------------------------------------------------------------------------
def build_segment_mkv_command(
    source: Path | str,
    start_s: float,
    end_s: float,
    out_mkv: Path | str,
    *,
    audio_count: int = 2,
    encoder: str = "h264_nvenc",
) -> list[str]:
    """Build VFR-safe 60 fps + separate-track pcm_s16le MKV segment render command."""
    first = max(0, round(float(start_s) * 60))
    frames = round(float(end_s) * 60) - first
    if frames <= 0:
        raise ValueError("No video frames in segment")
    a, d = first / 60, frames / 60
    fade_out_st = max(0.0, d - 0.05)
    n_audio = max(1, int(audio_count))

    filters = [f"[0:v:0]fps=60,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=2,trim=end_frame={frames}[v]"]
    maps = ["-map", "[v]"]
    for idx in range(n_audio):
        filters.append(
            f"[0:a:{idx}]aresample=48000:async=1:first_pts=0,apad,"
            f"atrim=end_sample={frames * 800},asetpts=N/SR/TB,afade=t=in:d=0.05,"
            f"afade=out:st={fade_out_st:.4f}:d=0.05[a{idx}]"
        )
        maps += ["-map", f"[a{idx}]"]

    if encoder == "h264_nvenc":
        v_codec = [
            "-c:v", "h264_nvenc", "-preset", "p5", "-pix_fmt", "yuv420p",
            "-rc", "vbr", "-b:v", "12M", "-maxrate", "14M", "-bufsize", "24M",
        ]
    else:
        v_codec = [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-maxrate", "14M", "-bufsize", "24M",
        ]

    return [
        "ffmpeg", "-v", "error", "-y", "-nostdin",
        "-ss", f"{a:.6f}", "-t", f"{d + 0.5:.6f}",
        "-i", str(Path(source)),
        "-filter_complex", ";".join(filters),
        *maps,
        *v_codec,
        "-c:a", "pcm_s16le",
        str(Path(out_mkv)),
    ]


def _valid_loudnorm_stats(stats: dict | None) -> bool:
    if not isinstance(stats, dict):
        return False
    try:
        return float(stats["input_i"]) >= -60 and all(
            math.isfinite(float(stats[k])) for k in
            ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset"))
    except (ValueError, TypeError, KeyError):
        return False


def measure_loudnorm_stats(audio_path: Path | str, *, mix_graph=None) -> dict | None:
    """Pass-1 loudnorm JSON measurement; returns None on silent/-inf/<-60 LUFS clips."""
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-i", str(Path(audio_path)),
    ]
    meter = f"{LONGFORM_LOUDNORM}:print_format=json"
    if mix_graph:
        cmd += ["-filter_complex", mix_graph + ";[mix]" + meter + "[meter]", "-map", "[meter]"]
    else:
        cmd += ["-map", "0:a:0", "-af", meter]
    cmd += ["-vn", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=1800, check=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", flags=re.S)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
    except ValueError:
        return None
    return parsed if _valid_loudnorm_stats(parsed) else None


def _premaster_graph(
    *,
    audio_count: int = 2,
    mic_gain_db: float = 0.0,
    beep_spans: list[tuple[float, float]] | None = None,
    duration_sec: float = 0.0,
) -> str:
    """Exactly the same track selection, conditioning, censorship and mix for both passes."""
    n_audio = max(1, int(audio_count))
    bounded_gain = min(audio_intake.MAX_AUTO_GAIN_DB, max(0.0, float(mic_gain_db)))
    filters: list[str] = []
    if n_audio >= 2:
        gain_part = f"volume={bounded_gain:.1f}dB," if bounded_gain > 0.0 else ""
        filters.append("[0:a:0]aresample=48000,aformat=channel_layouts=stereo[g]")
        mic_chain = f"[0:a:1]{gain_part}{audio_cleanup.VOCAL_FILTER},aresample=48000,aformat=channel_layouts=stereo"
        if beep_spans:
            enable_expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in beep_spans)
            filters.append(f"{mic_chain},volume=0:enable='{enable_expr}'[m_muted]")
            filters.append(
                f"sine=frequency=1000:duration={max(0.1, float(duration_sec)):.3f}:sample_rate=48000,"
                f"aformat=channel_layouts=stereo,volume=-14dB,volume=0:enable='not({enable_expr})'[beeps]"
            )
            filters.append("[m_muted][beeps]amix=inputs=2:duration=first:normalize=0[m]")
        else:
            filters.append(f"{mic_chain}[m]")
        filters.append("[g][m]amix=inputs=2:duration=first:normalize=0[mix]")
    else:
        base_chain = "[0:a:0]aresample=48000,aformat=channel_layouts=stereo"
        if beep_spans:
            enable_expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in beep_spans)
            filters.append(f"{base_chain},volume=0:enable='{enable_expr}'[m_muted]")
            filters.append(
                f"sine=frequency=1000:duration={max(0.1, float(duration_sec)):.3f}:sample_rate=48000,"
                f"aformat=channel_layouts=stereo,volume=-14dB,volume=0:enable='not({enable_expr})'[beeps]"
            )
            filters.append("[m_muted][beeps]amix=inputs=2:duration=first:normalize=0[mix]")
        else:
            filters.append(f"{base_chain}[mix]")

    return ";".join(filters)


def build_master_audio_command(stitched_mkv, out_wav, *, audio_count=2, mic_gain_db=0.,
                               beep_spans=None, duration_sec=0., loudnorm_stats=None):
    filters = [_premaster_graph(audio_count=audio_count, mic_gain_db=mic_gain_db,
                                beep_spans=beep_spans, duration_sec=duration_sec)]
    if _valid_loudnorm_stats(loudnorm_stats):
        ln_filter = (
            f"{LONGFORM_LOUDNORM}:"
            f"measured_I={loudnorm_stats['input_i']}:"
            f"measured_TP={loudnorm_stats['input_tp']}:"
            f"measured_LRA={loudnorm_stats['input_lra']}:"
            f"measured_thresh={loudnorm_stats['input_thresh']}:"
            f"offset={loudnorm_stats['target_offset']}:linear=true"
        )
    else:
        ln_filter = LONGFORM_LOUDNORM

    filters.append(f"[mix]{ln_filter},aresample=48000,alimiter=limit=0.95:level=0[aout]")
    return [
        "ffmpeg", "-v", "error", "-y", "-nostdin",
        "-i", str(Path(stitched_mkv)),
        "-filter_complex", ";".join(filters),
        "-map", "[aout]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
        str(Path(out_wav)),
    ]


def _default_mic_gain_db(source: Path, audio_count: int) -> float:
    if audio_count < 2 or not source.is_file():
        return 0.0
    try:
        report = audio_intake.inspect_recording_audio(source, sample_count=6, sample_sec=10.0)
        streams = report.get("streams") or []
        if len(streams) >= 2 and streams[1].get("classification") == "quiet":
            return float(streams[1].get("recommended_gain_db") or 0.0)
    except Exception:
        pass
    return 0.0


def _within_master_limits(stats):
    return bool(stats and abs(float(stats["input_i"]) + 14) <= 1.0 and float(stats["input_tp"]) <= 0)


def render_condensed_episode(
    source: Path | str,
    segments: list[tuple[float, float]],
    out_mp4: Path | str,
    *,
    audio_count: int = 2,
    encoder: str = "h264_nvenc",
    mic_gain_db: float | None = None,
    beep_spans: list[tuple[float, float]] | None = None,
    profanity_scanner=None,
    loudnorm_stats: dict | None = None,
    loudnorm_measurer=None,
    runner=None,
    verifier=None,
    tmp_parent: Path | None = None,
    min_free_bytes: int = MIN_RENDER_FREE_BYTES,
    retain_work: bool = False,
) -> dict:
    """Render one condensed episode with low peak temp disk, condensed-audio profanity scan,
    two-pass loudnorm (-inf guarded), early unlink of intermediates, and atomic replace."""
    src = Path(source)
    dest = Path(out_mp4)
    clean_segs = [(round(a*60)/60, round(b*60)/60) for a, b in segments if round(b*60) > round(a*60)]
    if not clean_segs:
        raise ValueError("No kept segments to render")
    expected_dur = sum(b - a for a, b in clean_segs)
    dest.parent.mkdir(parents=True, exist_ok=True)
    parent = Path(tmp_parent) if tmp_parent is not None else dest.parent
    parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(dest)
    if parent.stat().st_dev != dest.parent.stat().st_dev:
        # Keep the final rename atomic, and use the destination disk for the free-space check.
        parent = dest.parent
    if runner is None and min_free_bytes > 0:
        # Parts and stream-copy join coexist. Allow two 48 kHz stereo PCM streams and reserve.
        min_free_bytes = max(min_free_bytes, math.ceil(
            2 * expected_dur * (1_750_000 + 192_000 * audio_count) * 1.1) + 1024**3)
        free_b = shutil.disk_usage(parent).free
        if free_b < int(min_free_bytes):
            msg = (
                f"[longform] Deferring {dest.name}: low temp disk space "
                f"({free_b / 1024**3:.2f} GiB free, need >= {min_free_bytes / 1024**3:.1f} GiB)"
            )
            print(msg, flush=True)
            raise OSError(msg)

    run_cmd = (lambda cmd: subprocess.run(cmd, check=True, timeout=7200)) if runner is None else runner
    eff_gain = _default_mic_gain_db(src, audio_count) if mic_gain_db is None else float(mic_gain_db)
    active_encoder = encoder
    issued_commands: list[list[str]] = []
    unlinked_early: list[str] = []

    scratch = (nullcontext(tempfile.mkdtemp(dir=parent, prefix="cs-lf-ep-")) if retain_work
               else tempfile.TemporaryDirectory(dir=parent, prefix="cs-lf-ep-"))
    with scratch as tmp:
        work = Path(tmp)
        part_files = [work / f"seg_{i:04d}.mkv" for i in range(len(clean_segs))]
        for codec in dict.fromkeys((encoder, "libx264")):
            active_encoder = codec
            try:
                for (a, b), part in zip(clean_segs, part_files):
                    cmd = build_segment_mkv_command(src, a, b, part, audio_count=audio_count, encoder=codec)
                    issued_commands.append(cmd)
                    run_cmd(cmd)
                break
            except (RuntimeError, subprocess.SubprocessError):
                if codec != "h264_nvenc":
                    raise
                # Restart every part to keep codec configuration consistent.
                if retain_work:
                    part_files = [work / ("cpu_" + p.name) for p in part_files]

        concat_txt = work / "concat.txt"
        lines = []
        for pf in part_files:
            escaped = pf.resolve().as_posix().replace("'", r"'\''")
            lines.append(f"file '{escaped}'")
        concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

        stitched_mkv = work / "stitched.mkv"
        concat_cmd = [
            "ffmpeg", "-v", "error", "-y", "-nostdin",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-map", "0", "-c:v", "copy", "-c:a", "copy",
            str(stitched_mkv),
        ]
        issued_commands.append(concat_cmd)
        run_cmd(concat_cmd)

        # Free segment .mkv parts immediately once stitched.mkv is built.
        for pf in part_files:
            if not retain_work and pf.exists():
                pf.unlink(missing_ok=True)
                unlinked_early.append(pf.name)

        eff_beeps = list(beep_spans or ())
        if profanity_scanner is not None:
            t1_idx = 1 if audio_count >= 2 else 0
            t1_wav = work / "condensed_track1.wav"
            extract_t1_cmd = [
                "ffmpeg", "-v", "error", "-y", "-nostdin",
                "-i", str(stitched_mkv), "-map", f"0:a:{t1_idx}",
                "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                str(t1_wav),
            ]
            issued_commands.append(extract_t1_cmd)
            run_cmd(extract_t1_cmd)
            try:
                eff_beeps = list(profanity_scanner(t1_wav) or ())
            finally:
                if not retain_work and t1_wav.exists():
                    t1_wav.unlink(missing_ok=True)
                    unlinked_early.append(t1_wav.name)

        eff_stats = loudnorm_stats
        if eff_stats is None:
            if loudnorm_measurer is not None:
                eff_stats = loudnorm_measurer(stitched_mkv)
            elif runner is None:
                eff_stats = measure_loudnorm_stats(stitched_mkv, mix_graph=_premaster_graph(
                    audio_count=audio_count, mic_gain_db=eff_gain, beep_spans=eff_beeps,
                    duration_sec=expected_dur))
        used_two_pass = _valid_loudnorm_stats(eff_stats)

        mastered_wav = work / "mastered.wav"
        master_cmd = build_master_audio_command(
            stitched_mkv, mastered_wav,
            audio_count=audio_count, mic_gain_db=eff_gain,
            beep_spans=eff_beeps, duration_sec=expected_dur,
            loudnorm_stats=eff_stats if used_two_pass else None,
        )
        issued_commands.append(master_cmd)
        run_cmd(master_cmd)

        partial_mp4 = work / "final.mp4"
        mux_cmd = [
            "ffmpeg", "-v", "error", "-y", "-nostdin",
            "-i", str(stitched_mkv), "-i", str(mastered_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ac", "2",
            "-movflags", "+faststart",
            str(partial_mp4),
        ]
        issued_commands.append(mux_cmd)
        run_cmd(mux_cmd)

        final_stats = measure_loudnorm_stats(partial_mp4) if runner is None else None
        correction_db = None
        if final_stats and not _within_master_limits(final_stats):
            # Dynamic loudnorm and AAC can miss the target. Retry once from PCM, never from AAC.
            correction_db = round(-14.0 - float(final_stats["input_i"]), 3)
            if abs(correction_db) <= 4:
                partial_mp4 = work / "corrected.mp4"
                retry_cmd = mux_cmd[:-1] + [
                    "-af", f"volume={correction_db}dB,alimiter=limit=0.86:level=0:latency=1",
                    str(partial_mp4),
                ]
                issued_commands.append(retry_cmd)
                run_cmd(retry_cmd)
                final_stats = measure_loudnorm_stats(partial_mp4)
        if runner is None and not _within_master_limits(final_stats):
            raise ValueError(f"Final AAC loudness or peak outside tolerance: {final_stats}")

        # Keep lossless inputs until the final AAC passes verification.
        for leftover in (mastered_wav, stitched_mkv):
            if not retain_work and leftover.exists():
                leftover.unlink(missing_ok=True)
                unlinked_early.append(leftover.name)

        if verifier is None:
            if __package__:
                from . import episode_splitter
            else:
                import episode_splitter
            digest = episode_splitter.verify(partial_mp4, expected_dur)
        else:
            digest = verifier(partial_mp4, expected_dur)

        if partial_mp4.is_file():
            os.replace(partial_mp4, dest)

    return {
        "file": str(dest),
        "duration_sec": round(expected_dur, 3),
        "segments": len(clean_segs),
        "encoder": active_encoder,
        "mic_gain_db": round(eff_gain, 1),
        "beeps": len(eff_beeps),
        "two_pass_loudnorm": used_two_pass,
        "final_loudness": final_stats,
        "correction_db": correction_db,
        "unlinked_early": unlinked_early,
        "sha256": digest,
        "commands": issued_commands,
    }


def format_dry_run_report(
    video_name: str,
    verdict: dict,
    episodes: list[list[tuple[float, float]]],
) -> str:
    """Human-readable summary printed by --longform-dry-run."""
    lines = [
        f"[longform][DRY-RUN] {video_name}",
        f"  Verdict: {verdict['decision']} ({verdict['reason']})",
        f"  Raw: {verdict['raw_minutes']:.2f} min -> Kept: {verdict['minutes']:.2f} min ({verdict['cut_pct']:.1f}% cut)",
        f"  Hot moments inside kept spans: {verdict['hot_moments']} ({verdict['moments_per_10min']:.2f} / 10m) | story_game={verdict['story_game']}",
        f"  Episodes planned: {len(episodes)}",
    ]
    for i, ep in enumerate(episodes, 1):
        ep_dur = _seg_list_duration(ep)
        s0, e0 = ep[0][0], ep[-1][1]
        lines.append(
            f"    Ep {i}: {ep_dur/60:.2f} min ({len(ep)} kept spans, source {s0/60:.2f}m -> {e0/60:.2f}m)"
        )
    return "\n".join(lines)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
