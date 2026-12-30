"""Unit-ID Editorial Architecture core engine.

Python owns 100% of timestamps, dead-screen detection, duration budgeting, tail snapping,
frame quantization (60 fps), and caption rebasing. Gemini only selects Unit IDs, priorities,
hook text, SFX anchors, and word-index caption fixes in one single multimodal call.
"""
from __future__ import annotations

import copy
import gc
from pathlib import Path
import re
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

if __package__:
    from . import audio_mix, hinglish_captions
else:
    import audio_mix
    import hinglish_captions

from clipsurge import env_config

FPS = 60
WINDOW_BEFORE_PEAK = 55.0
WINDOW_AFTER_PEAK = 30.0
TAIL_SNAP_MAX = 3.0
AUDIO_DECAY_MAX = 1.2
MAX_DOWNED_SEC = 3.0
GAMING_HOTWORDS = "helicopter revive sniper grenade squad enemy reload headshot clutch"
WHISPER_DIR = _ROOT / "models" / "whisper"
TMP_DIR = _ROOT / "data" / "cache" / "tmp"

BANNED_HOOKS = frozenset({
    "bhai yeh kya scene hai",
    "bhai ye kya scene hai",
    "kya scene hai bhai",
    "funny gaming moment",
    "gameplay highlight",
})


def quantize_60(t: float) -> float:
    """Quantize a timestamp in seconds to the nearest 60 fps frame boundary."""
    return round(round(float(t) * FPS) / FPS, 6)


# ---------------------------------------------------------------------------
# A. Asymmetric 85s inspection window (peak - 55s .. peak + 30s)
# ---------------------------------------------------------------------------
def asymmetric_window(
    peak_sec: float,
    source_duration: float,
    *,
    before: float = WINDOW_BEFORE_PEAK,
    after: float = WINDOW_AFTER_PEAK,
) -> tuple[float, float]:
    """Return clamped (start, end) anchored asymmetrically around peak_sec."""
    dur = max(0.0, float(source_duration))
    peak = max(0.0, min(dur, float(peak_sec)))
    start = max(0.0, peak - float(before))
    end = min(dur, peak + float(after))
    return round(start, 3), round(end, 3)


def merge_peak_windows(
    peaks: list[dict],
    source_duration: float,
    *,
    before: float = WINDOW_BEFORE_PEAK,
    after: float = WINDOW_AFTER_PEAK,
) -> list[dict]:
    """Build asymmetric windows around ranked peaks and merge/dedupe overlapping spans."""
    if not peaks:
        return []
    expanded = []
    for p in peaks:
        score = float(p.get("total_score", p.get("score", 0.0)))
        # Anchor peak at explicit peak_sec, or midpoint of candidate window if absent.
        if "peak_sec" in p:
            peak_s = float(p["peak_sec"])
        else:
            peak_s = (float(p["start"]) + float(p["end"])) / 2.0
        ws, we = asymmetric_window(peak_s, source_duration, before=before, after=after)
        expanded.append({
            **p,
            "peak_sec": round(peak_s, 3),
            "start": ws,
            "end": we,
            "total_score": score,
        })
    expanded.sort(key=lambda x: x["start"])
    merged: list[dict] = []
    for item in expanded:
        if merged and item["start"] <= merged[-1]["end"]:
            prev = merged[-1]
            # Merge spans; keep highest-scored peak metadata and extend window bounds.
            if item["total_score"] > prev["total_score"]:
                winner = dict(item)
                winner["start"] = min(prev["start"], item["start"])
                winner["end"] = max(prev["end"], item["end"])
                merged[-1] = winner
            else:
                prev["end"] = max(prev["end"], item["end"])
        else:
            merged.append(item)
    merged.sort(key=lambda x: (-x["total_score"], x["start"]))
    return merged


# ---------------------------------------------------------------------------
# B. VFR-safe Whisper extraction + CUDA OOM fallback (large-v3-turbo -> small)
# ---------------------------------------------------------------------------
def _clear_cuda_cache() -> None:
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def extract_mic_wav(
    video_path: Path | str,
    out_wav: Path | str,
    *,
    stream_index: int = 1,
    start_s: float | None = None,
    duration_s: float | None = None,
) -> Path:
    """Extract VFR-aligned 16 kHz mono WAV from ShadowPlay mic stream."""
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin"]
    if start_s is not None and float(start_s) > 0:
        cmd += ["-ss", f"{float(start_s):.3f}"]
    if duration_s is not None:
        cmd += ["-t", f"{float(duration_s):.3f}"]
    cmd += [
        "-i", str(Path(video_path)),
        "-map", f"0:a:{int(stream_index)}",
        "-af", "aresample=async=1:first_pts=0",
        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(out),
    ]
    subprocess.run(cmd, check=True, timeout=600)
    return out


def extract_mic_mp3(
    video_path: Path | str,
    out_mp3: Path | str,
    *,
    stream_index: int = 1,
    start_s: float = 0.0,
    duration_s: float = 85.0,
    bitrate: str = "28k",
) -> Path | None:
    """Compress a short mono mic window to 24-32 kbps MP3 (~250-350 KB for 85s) for multimodal LLM."""
    out = Path(out_mp3)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-nostdin",
        "-ss", f"{max(0.0, float(start_s)):.3f}",
        "-t", f"{max(1.0, float(duration_s)):.3f}",
        "-i", str(Path(video_path)),
        "-map", f"0:a:{int(stream_index)}",
        "-af", "aresample=async=1:first_pts=0",
        "-ac", "1", "-ar", "16000", "-b:a", str(bitrate),
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=120)
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 100:
        return None
    return out


def load_whisper_model(
    model_name: str | None = None,
    compute_type: str | None = None,
    *,
    fallback_model: str | None = None,
    fallback_compute_type: str | None = None,
    model_cls=None,
    download_root: Path | None = None,
):
    """Load WHISPER_MODEL (default large-v3-turbo); auto-fallback to small/int8 on CUDA OOM/runtime error."""
    primary = model_name or env_config.whisper_model()
    primary_ct = compute_type or env_config.whisper_compute_type()
    fb_model = fallback_model or env_config.whisper_fallback_model()
    fb_ct = fallback_compute_type or env_config.whisper_fallback_compute_type()
    dl_root = str(download_root or WHISPER_DIR)

    if model_cls is None:
        import clipsurge.config  # registers nvidia CUDA DLLs
        from faster_whisper import WhisperModel
        model_cls = WhisperModel

    try:
        m = model_cls(primary, device="cuda", compute_type=primary_ct, download_root=dl_root)
        return m, primary
    except (RuntimeError, MemoryError, OSError) as exc:
        print(
            f"[clipsurge_edit] Whisper '{primary}' ({primary_ct}) failed ({type(exc).__name__}: {exc}); "
            f"clearing CUDA cache and falling back to '{fb_model}' ({fb_ct}).",
            file=sys.stderr,
            flush=True,
        )
        _clear_cuda_cache()
        m = model_cls(fb_model, device="cuda", compute_type=fb_ct, download_root=dl_root)
        return m, fb_model


def romanize_words(words: list[tuple[int, float, float, str]]) -> list[tuple[int, float, float, str]]:
    """Pre-Romanize Devanagari & Urdu/Perso-Arabic words to ASCII Hindustani BEFORE sending to Gemini."""
    out: list[tuple[int, float, float, str]] = []
    for i, t0, t1, w in words:
        clean = hinglish_captions.sanitize_ascii_roman(w)
        if clean:
            out.append((int(i), round(float(t0), 3), round(float(t1), 3), clean))
    return out


def _collect_words_from_segments(segs, offset_s: float) -> list[tuple[int, float, float, str]]:
    raw_words: list[tuple[int, float, float, str]] = []
    idx = 0
    for seg in segs:
        seg_words = getattr(seg, "words", None)
        if seg_words:
            for w in seg_words:
                tok = (getattr(w, "word", "") or "").strip()
                if not tok:
                    continue
                t0 = round(float(offset_s) + float(w.start), 3)
                t1 = round(float(offset_s) + max(float(w.end), float(w.start) + 0.05), 3)
                raw_words.append((idx, t0, t1, tok))
                idx += 1
        else:
            txt = (getattr(seg, "text", "") or "").strip()
            if txt:
                toks = txt.split()
                span = max(0.1, float(seg.end) - float(seg.start))
                step = span / max(1, len(toks))
                for k, tok in enumerate(toks):
                    t0 = round(float(offset_s) + float(seg.start) + k * step, 3)
                    t1 = round(t0 + step, 3)
                    raw_words.append((idx, t0, t1, tok))
                    idx += 1
    return romanize_words(raw_words)


def transcribe_words_source_time(
    video_path: Path | str,
    *,
    stream_index: int = 1,
    start_s: float = 0.0,
    duration_s: float | None = None,
    model=None,
    model_cls=None,
    download_root: Path | None = None,
) -> tuple[list[tuple[int, float, float, str]], str]:
    """Extract VFR-safe mic WAV, transcribe word timestamps in SOURCE seconds, and pre-Romanize."""
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TMP_DIR, prefix="cs-uword-") as tmp:
        wav_path = extract_mic_wav(
            video_path, Path(tmp) / "mic.wav",
            stream_index=stream_index, start_s=start_s, duration_s=duration_s,
        )
        owns_model = model is None
        used_name = "provided"
        active_model = model
        if active_model is None:
            active_model, used_name = load_whisper_model(
                model_cls=model_cls, download_root=download_root,
            )
        kwargs = dict(
            language="hi",
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
            beam_size=5,
            hotwords=GAMING_HOTWORDS,
        )
        try:
            segs, _ = active_model.transcribe(str(wav_path), **kwargs)
            words = _collect_words_from_segments(list(segs), start_s)
        except (RuntimeError, MemoryError) as exc:
            fb_model = env_config.whisper_fallback_model()
            fb_ct = env_config.whisper_fallback_compute_type()
            print(
                f"[clipsurge_edit] Whisper transcribe failed ({type(exc).__name__}); "
                f"falling back to '{fb_model}' ({fb_ct}).",
                file=sys.stderr,
                flush=True,
            )
            if owns_model:
                active_model = None
            _clear_cuda_cache()
            active_model, used_name = load_whisper_model(
                fb_model, fb_ct, fallback_model=fb_model, fallback_compute_type=fb_ct,
                model_cls=model_cls, download_root=download_root,
            )
            owns_model = True
            segs, _ = active_model.transcribe(str(wav_path), **kwargs)
            words = _collect_words_from_segments(list(segs), start_s)
        finally:
            if owns_model and active_model is not None:
                active_model = None
                _clear_cuda_cache()
    return words, used_name


# ---------------------------------------------------------------------------
# D. Conservative dead-screen detection + audio RMS envelopes
# ---------------------------------------------------------------------------
def sample_frames(
    video_path: Path | str,
    start_s: float,
    end_s: float,
    *,
    fps: float = 2.0,
    width: int = 160,
    height: int = 90,
) -> np.ndarray:
    """Sample [start_s, end_s] at `fps` into an (N, height, width, 3) uint8 RGB array."""
    dur = max(0.5, float(end_s) - float(start_s))
    frame_bytes = width * height * 3
    cmd = [
        "ffmpeg", "-v", "error", "-nostdin",
        "-ss", f"{max(0.0, float(start_s)):.3f}", "-t", f"{dur:.3f}",
        "-i", str(Path(video_path)), "-an",
        "-vf", f"fps={fps},scale={width}:{height},format=rgb24",
        "-f", "rawvideo", "-",
    ]
    try:
        raw = subprocess.check_output(cmd, timeout=90)
    except Exception:
        return np.zeros((0, height, width, 3), dtype=np.uint8)
    n = len(raw) // frame_bytes
    if n <= 0:
        return np.zeros((0, height, width, 3), dtype=np.uint8)
    return np.frombuffer(raw[: n * frame_bytes], dtype=np.uint8).reshape(n, height, width, 3)


def _rgb_luma_sat(frames_rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return per-frame (luma[N,H,W] in 0..255, mean_sat[N] in 0..1)."""
    f = frames_rgb.astype(np.float32)
    luma = 0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]
    mx = np.max(f, axis=-1)
    mn = np.min(f, axis=-1)
    sat = np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    return luma, np.mean(sat, axis=(1, 2))


def compute_baseline_sat(
    video_path: Path | str,
    total_dur: float,
    *,
    samples: int = 6,
) -> float:
    """Cheap median saturation across the recording so dark/night scenes aren't misread as downed."""
    sats = []
    dur = max(1.0, float(total_dur))
    for i in range(max(1, int(samples))):
        ts = min(dur - 0.5, (i + 0.5) * dur / max(1, int(samples)))
        arr = sample_frames(video_path, max(0.0, ts), min(dur, ts + 0.6), fps=2.0)
        if len(arr):
            _, ms = _rgb_luma_sat(arr)
            sats.append(float(np.median(ms)))
    if not sats:
        return 0.35
    return max(0.08, float(np.median(sats)))


def dead_runs(
    frames_rgb: np.ndarray,
    window_start: float,
    *,
    fps: float = 2.0,
    baseline_sat: float = 0.35,
    min_run_sec: float = 1.5,
) -> list[dict]:
    """Detect conservative dead runs >= min_run_sec: black (hard), static (soft), downed (soft)."""
    if frames_rgb.ndim != 4 or len(frames_rgb) == 0:
        return []
    luma, mean_sat = _rgb_luma_sat(frames_rgb)
    n = len(frames_rgb)
    dt = 1.0 / float(fps)
    labels: list[str | None] = []
    for i in range(n):
        mean_l = float(np.mean(luma[i]))
        if mean_l < 16.0:
            labels.append("black")
            continue
        if i > 0 and float(np.mean(np.abs(luma[i] - luma[i - 1]))) < 0.8:
            labels.append("static")
            continue
        if float(mean_sat[i]) < 0.30 * max(0.01, float(baseline_sat)) and mean_l >= 22.0:
            labels.append("downed")
            continue
        labels.append(None)

    runs: list[dict] = []
    i = 0
    while i < n:
        kind = labels[i]
        if kind is None:
            i += 1
            continue
        first = i
        while i < n and labels[i] == kind:
            i += 1
        span = (i - first) * dt
        if span + 1e-6 >= float(min_run_sec):
            runs.append({
                "kind": kind,
                "start": round(float(window_start) + first * dt, 3),
                "end": round(float(window_start) + i * dt, 3),
            })
    return runs


def sample_audio_rms(
    video_path: Path | str,
    stream_index: int,
    window_start: float,
    window_end: float,
    *,
    chunk_sec: float = 0.25,
) -> list[tuple[float, float]]:
    """Return normalized (source_time_sec, rms_0_to_1) samples for one audio stream."""
    sr = 8000
    dur = max(0.5, float(window_end) - float(window_start))
    chunk_n = max(1, int(round(sr * chunk_sec)))
    try:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-v", "error", "-nostdin",
                "-ss", f"{max(0.0, float(window_start)):.3f}", "-t", f"{dur:.3f}",
                "-i", str(Path(video_path)), "-vn",
                "-map", f"0:a:{int(stream_index)}",
                "-ac", "1", "-ar", str(sr), "-f", "s16le", "-",
            ],
            timeout=45,
        )
    except Exception:
        return []
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    n_chunks = pcm.size // chunk_n
    if n_chunks <= 0:
        return []
    rms = np.sqrt(np.mean(pcm[: n_chunks * chunk_n].reshape(n_chunks, chunk_n) ** 2, axis=1))
    scale = max(1e-4, float(np.percentile(rms, 95)))
    norm = np.clip(rms / scale, 0.0, 1.0)
    return [(round(float(window_start) + i * chunk_sec, 3), round(float(norm[i]), 3)) for i in range(n_chunks)]


# ---------------------------------------------------------------------------
# E. Word-safe units & unit-labeled contact sheet
# ---------------------------------------------------------------------------
def _energy_stats(samples: list[tuple[float, float]], a: float, b: float) -> tuple[float, float]:
    """Return (mean_rms, peak_sec) within [a, b]."""
    in_win = [(t, v) for t, v in (samples or ()) if a <= t <= b]
    if not in_win:
        return 0.0, round((a + b) / 2.0, 3)
    mean_v = sum(v for _, v in in_win) / len(in_win)
    peak_t = max(in_win, key=lambda pair: pair[1])[0]
    return round(mean_v, 3), round(peak_t, 3)


def _inside_word(t: float, words: list[tuple[int, float, float, str]]) -> bool:
    return any(t0 + 0.01 < t < t1 - 0.01 for _, t0, t1, _ in words)


def _nearest_safe_cut(
    target: float,
    lo: float,
    hi: float,
    words: list[tuple[int, float, float, str]],
    forced_cuts: list[float],
) -> float:
    """Pick a cut point strictly outside active Whisper words, preferring dead-run boundaries."""
    best = None
    best_dist = 1e9
    # Candidate 1: forced dead-run boundaries inside [lo, hi]
    for c in forced_cuts:
        if lo <= c <= hi and not _inside_word(c, words):
            d = abs(c - target)
            if d < best_dist:
                best, best_dist = c, d
    if best is not None and best_dist <= 1.2:
        return best
    # Candidate 2: word boundaries / silence gaps inside [lo, hi]
    gaps = []
    for _, t0, t1, _ in words:
        for edge in (t0, t1):
            if lo <= edge <= hi and not _inside_word(edge, words):
                gaps.append(edge)
    if gaps:
        return min(gaps, key=lambda x: abs(x - target))
    if not _inside_word(target, words):
        return target
    # Fallback: closest word boundary even if slightly outside [lo, hi]
    edges = [e for _, t0, t1, _ in words for e in (t0, t1)]
    if edges:
        return min(edges, key=lambda x: abs(x - target))
    return target


def build_units(
    window_start: float,
    window_end: float,
    words: list[tuple[int, float, float, str]],
    game_rms: list[tuple[float, float]] = (),
    mic_rms: list[tuple[float, float]] = (),
    runs: list[dict] = (),
    *,
    target: float = 3.5,
    longest: float = 5.0,
    min_unit: float = 0.5,
) -> list[dict]:
    """Slice [window_start, window_end] into word-safe ~3.5s units (max 5.0s, min 0.5s)."""
    ws, we = float(window_start), float(window_end)
    if we - ws < min_unit:
        return []
    win_words = [(i, t0, t1, w) for i, t0, t1, w in words if t1 > ws and t0 < we]
    forced = sorted({
        round(max(ws, min(we, float(t))), 3)
        for r in (runs or ())
        for t in (r["start"], r["end"])
        if ws + min_unit <= float(t) <= we - min_unit
    })

    cuts = [ws]
    cur = ws
    while we - cur > longest:
        # Respect any forced dead-run boundary inside (cur + min_unit, cur + longest]
        in_forced = [c for c in forced if cur + min_unit <= c <= cur + longest]
        if in_forced:
            nxt = min(in_forced, key=lambda c: abs(c - (cur + target)))
            if _inside_word(nxt, win_words):
                nxt = _nearest_safe_cut(nxt, cur + min_unit, cur + longest, win_words, forced)
        else:
            lo = cur + max(min_unit, target * 0.5)
            hi = min(we - min_unit, cur + longest)
            nxt = _nearest_safe_cut(min(we - min_unit, cur + target), lo, hi, win_words, forced)
        nxt = round(max(cur + min_unit, min(we, nxt)), 3)
        if nxt <= cur + 0.05:
            break
        cuts.append(nxt)
        cur = nxt
    if we - cuts[-1] < min_unit and len(cuts) > 1:
        cuts[-1] = round(we, 3)
    else:
        cuts.append(round(we, 3))

    units: list[dict] = []
    for idx, (a, b) in enumerate(zip(cuts, cuts[1:])):
        if b - a < 0.05:
            continue
        u_dur = b - a
        flags_set = set()
        for r in (runs or ()):
            ov = min(b, float(r["end"])) - max(a, float(r["start"]))
            if ov > 0 and ov >= min(0.5, u_dur * 0.45):
                flags_set.add(r["kind"])
        g_mean, g_peak = _energy_stats(game_rms, a, b)
        m_mean, _ = _energy_stats(mic_rms, a, b)
        u_words = [(i, t0, t1, w) for i, t0, t1, w in win_words if (t0 + t1) / 2.0 >= a and (t0 + t1) / 2.0 < b]
        flags_upper = sorted(f.upper() for f in flags_set)
        units.append({
            "id": f"U{idx:02d}",
            "index": idx,
            "start": round(a, 3),
            "end": round(b, 3),
            "flags": flags_upper,
            "black": "black" in flags_set,
            "static": "static" in flags_set,
            "downed": "downed" in flags_set,
            "game": g_mean,
            "mic": m_mean,
            "peak_game_sec": g_peak,
            "words": u_words,
        })
    return units


def format_unit_table(units: list[dict]) -> str:
    """Format compact unit table for Gemini."""
    lines = []
    for u in units:
        tag = f" [{' '.join(u['flags'])}]" if u["flags"] else ""
        w_str = " ".join(f"{i}:{w}" for i, _, _, w in u.get("words") or ())
        line = f"{u['id']} {u['start']:.1f}-{u['end']:.1f}{tag} game={u['game']:.2f} mic={u['mic']:.2f}"
        if w_str:
            line += f" | {w_str}"
        lines.append(line)
    return "\n".join(lines)


def build_unit_contact_sheet(
    video_path: Path | str,
    units: list[dict],
    *,
    out_path: Path,
    tile_width: int = 384,
    tile_height: int = 216,
    jpeg_quality: int = 72,
) -> Path:
    """Render readable unit-ID-labeled contact sheet (skips BLACK units to save grid space)."""
    import cv2

    live = [u for u in units if not u.get("black")]
    if not live:
        live = list(units)
    n = max(1, len(live))
    cols = 4 if n <= 16 else 5
    rows = (n + cols - 1) // cols
    canvas = np.zeros((rows * tile_height, cols * tile_width, 3), dtype=np.uint8)
    video = Path(video_path)
    with tempfile.TemporaryDirectory(prefix="cs-usheet-") as tmp:
        tmp_dir = Path(tmp)
        for idx, u in enumerate(live):
            mid = (float(u["start"]) + float(u["end"])) / 2.0
            tile_file = tmp_dir / f"{u['id']}.jpg"
            cmd = [
                "ffmpeg", "-v", "error", "-y", "-nostdin",
                "-ss", f"{mid:.3f}", "-i", str(video),
                "-frames:v", "1",
                "-vf", f"scale={tile_width}:{tile_height}:force_original_aspect_ratio=increase,crop={tile_width}:{tile_height}",
                "-q:v", "4", str(tile_file),
            ]
            subprocess.run(cmd, check=False, capture_output=True, timeout=20)
            frame = cv2.imread(str(tile_file)) if tile_file.is_file() else None
            if frame is None:
                frame = np.zeros((tile_height, tile_width, 3), dtype=np.uint8)
            badge = u["id"]
            if u.get("flags"):
                badge += " " + u["flags"][0]
            bw = min(tile_width - 12, 16 + len(badge) * 16)
            cv2.rectangle(frame, (6, 6), (bw, 40), (10, 12, 18), -1)
            cv2.putText(frame, badge, (12, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.78, (70, 255, 206), 2, cv2.LINE_AA)
            r, c = divmod(idx, cols)
            canvas[r * tile_height:(r + 1) * tile_height, c * tile_width:(c + 1) * tile_width] = frame

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    quality = int(jpeg_quality)
    ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("Failed to encode unit contact sheet JPEG")
    while len(buf) > 260_000 and quality > 42:
        quality -= 10
        ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            break
    target.write_bytes(buf.tobytes())
    return target


# ---------------------------------------------------------------------------
# F. Structured JSON schema helper (strips additionalProperties for Gemini SDK)
# ---------------------------------------------------------------------------
def strip_additional_properties(schema: dict) -> dict:
    """Recursively remove 'additionalProperties' for compatibility with Google GenAI SDK."""
    cleaned = copy.deepcopy(schema)

    def _walk(node):
        if isinstance(node, dict):
            node.pop("additionalProperties", None)
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(cleaned)
    return cleaned


def build_unit_response_schema(valid_sfx_keys: list[str] | None = None, *, strip_extra: bool = True) -> dict:
    """Build strict JSON schema committing to climax_unit BEFORE selecting setup keep units."""
    sfx_name_prop: dict = {"type": "string"}
    if valid_sfx_keys:
        sfx_name_prop["enum"] = sorted(set(valid_sfx_keys))
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "decision", "reason", "climax_unit", "payoff_end_unit",
            "keep", "hook", "youtube_title", "youtube_description", "sfx", "fixes",
        ],
        "properties": {
            "decision": {"type": "string", "enum": ["APPROVE", "REJECT"]},
            "reason": {"type": "string"},
            "climax_unit": {"type": "string"},
            "payoff_end_unit": {"type": "string"},
            "keep": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["u", "p"],
                    "properties": {
                        "u": {"type": "string"},
                        "p": {"type": "integer", "enum": [1, 2, 3]},
                    },
                },
            },
            "hook": {"type": "string"},
            "youtube_title": {"type": "string"},
            "youtube_description": {"type": "string"},
            "sfx": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["u", "anchor", "name"],
                    "properties": {
                        "u": {"type": "string"},
                        "anchor": {"type": "string", "enum": ["cut", "impact"]},
                        "name": sfx_name_prop,
                    },
                },
            },
            "fixes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["i", "t"],
                    "properties": {
                        "i": {"type": "integer"},
                        "t": {"type": "string"},
                    },
                },
            },
        },
    }
    return strip_additional_properties(schema) if strip_extra else schema


# ---------------------------------------------------------------------------
# G. Climax-protected budget, tail snap, zero-drift captions, SFX & plan_short
# ---------------------------------------------------------------------------
def _merge_kept_units(kept: list[dict], *, gap_tol: float = 0.12) -> list[tuple[float, float]]:
    if not kept:
        return []
    ordered = sorted(kept, key=lambda u: (u["start"], u["index"]))
    segs: list[tuple[float, float]] = []
    for u in ordered:
        a, b = float(u["start"]), float(u["end"])
        if segs and a - segs[-1][1] <= gap_tol:
            segs[-1] = (segs[-1][0], max(segs[-1][1], b))
        else:
            segs.append((a, b))
    return segs


def _total_dur(segs: list[tuple[float, float]]) -> float:
    return sum(max(0.0, b - a) for a, b in segs)


def fit_budget(
    units: list[dict],
    keep_items: list[dict],
    climax_id: str,
    payoff_end_id: str,
    *,
    soft_min: float | None = None,
    ideal_max: float | None = None,
    hard_max: float | None = None,
    max_downed: float = MAX_DOWNED_SEC,
) -> list[dict]:
    """Trim backwards from climax: lock climax + final 2 live units up to payoff_end_unit."""
    s_min = env_config.short_soft_min_seconds() if soft_min is None else float(soft_min)
    i_max = env_config.short_ideal_max_seconds() if ideal_max is None else float(ideal_max)
    h_max = env_config.short_hard_max_seconds() if hard_max is None else float(hard_max)

    by_id = {u["id"]: u for u in units}
    payoff_id = payoff_end_id
    def live(unit):
        return not (unit.get("black") or unit.get("static"))
    if any(uid not in by_id or not live(by_id[uid]) for uid in (climax_id, payoff_id)):
        return []
    if by_id[payoff_id]["index"] < by_id[climax_id]["index"]:
        return []

    prio: dict[str, int] = {}
    for item in keep_items or ():
        if not isinstance(item, dict):
            continue
        uid = str(item.get("u") or "").strip()
        if uid not in by_id:
            continue
        try:
            p = max(1, min(3, int(item.get("p", 2))))
        except (TypeError, ValueError):
            p = 2
        prio[uid] = max(prio.get(uid, 0), p)

    # Ensure climax & payoff are always kept at priority 3.
    prio[climax_id] = 3
    prio[payoff_id] = 3

    tail_live = [u for u in units if live(u)
                 and by_id[climax_id]["index"] <= u["index"] <= by_id[payoff_id]["index"]]
    locked = {climax_id, payoff_id}
    for u in tail_live[-2:]:
        locked.add(u["id"])
        prio[u["id"]] = 3
    active = {uid: by_id[uid] for uid in prio if live(by_id[uid])
              and by_id[uid]["index"] <= by_id[payoff_id]["index"]}

    def _cur_total() -> float:
        return sum(u["end"] - u["start"] for u in active.values())

    # Cap all DOWNED footage at MAX_DOWNED_SEC (3.0s).
    def _downed_dur() -> float:
        return sum(u["end"] - u["start"] for u in active.values() if u.get("downed"))

    while _downed_dur() > max_downed + 1e-6:
        downed_cands = [
            u for uid, u in active.items()
            if u.get("downed") and uid not in locked
        ]
        if not downed_cands:
            return []
        victim = min(downed_cands, key=lambda u: (prio.get(u["id"], 1), u["mic"] + u["game"], u["index"]))
        active.pop(victim["id"], None)

    # Trim > ideal_max (38s): drop p=1 then p=2 non-locked units sorted by (priority, mic+game, index).
    for tier in (1, 2):
        while _cur_total() > i_max + 1e-6:
            cands = [
                u for uid, u in active.items()
                if uid not in locked and prio.get(uid, 1) == tier
            ]
            if not cands:
                break
            victim = min(cands, key=lambda u: (u["mic"] + u["game"], u["index"]))
            active.pop(victim["id"], None)

    # Trim > hard_max (45s): drop lowest-energy non-locked p=3 lead-in units (never touch locked climax/payoff).
    while _cur_total() > h_max + 1e-6:
        cands = [
            u for uid, u in active.items()
            if uid not in locked and u["index"] < by_id[climax_id]["index"]
        ]
        if not cands:
            cands = [u for uid, u in active.items() if uid not in locked]
        if not cands:
            break
        victim = min(cands, key=lambda u: (u["mic"] + u["game"], u["index"]))
        active.pop(victim["id"], None)

    # Restore energetic preceding non-dead lead-in units if under soft_min (20s).
    while _cur_total() < s_min - 1e-6 and active:
        earliest_idx = min(u["index"] for u in active.values())
        if earliest_idx <= 0:
            break
        prev = units[earliest_idx - 1]
        if not live(prev):
            break
        if prev.get("downed") and _downed_dur() + (prev["end"] - prev["start"]) > max_downed + 1e-6:
            break
        if max(prev["mic"], prev["game"]) < 0.35:
            break
        if _cur_total() + (prev["end"] - prev["start"]) > i_max:
            break
        active[prev["id"]] = prev

    if _cur_total() > h_max + 1e-6:
        return []
    return sorted(active.values(), key=lambda u: (u["start"], u["index"]))


def extend_tail(
    segments: list[tuple[float, float]],
    words: list[tuple[int, float, float, str]],
    mic_rms: list[tuple[float, float]] = (),
    game_rms: list[tuple[float, float]] = (),
    runs: list[dict] = (),
    *,
    max_extend: float = TAIL_SNAP_MAX,
    abs_max: float = 48.0,
    audio_decay_max: float = AUDIO_DECAY_MAX,
) -> list[tuple[float, float]]:
    """Extend final segment end by up to min(3.0, 48-total) to finish active speech + decay,
    stopping immediately before any black or static dead run."""
    if not segments:
        return []
    out = list(segments)
    total = _total_dur(out)
    budget = min(float(max_extend), max(0.0, float(abs_max) - total))
    if budget <= 0.0:
        return [(quantize_60(a), quantize_60(b)) for a, b in out]

    last_a, cur_end = out[-1]
    # Hard ceiling: earliest black/static run at or after cur_end - 0.1s.
    dead_stops = [
        float(r["start"]) for r in (runs or ())
        if r.get("kind") in {"black", "static"} and float(r["end"]) > cur_end
    ]
    hard_cap = cur_end + budget
    if dead_stops:
        hard_cap = min(hard_cap, max(cur_end, min(dead_stops)))

    target_end = cur_end
    # 1. Chain active Whisper words (gap < 0.3s) to finish sentence cleanly.
    sorted_words = sorted(words, key=lambda w: w[1])
    for _, t0, t1, _ in sorted_words:
        if t1 <= target_end:
            continue
        if t0 - target_end <= 0.30 and t1 <= hard_cap:
            target_end = min(hard_cap, max(target_end, t1))
        else:
            hard_cap = min(hard_cap, max(target_end, t0))
            break

    # 2. Allow up to +1.2s audio decay while max(mic_rms, game_rms) > 0.15.
    decay_cap = min(hard_cap, target_end + float(audio_decay_max))
    merged_rms: dict[float, float] = {}
    for t, v in (mic_rms or ()):
        if target_end <= t <= decay_cap:
            merged_rms[t] = max(merged_rms.get(t, 0.0), float(v))
    for t, v in (game_rms or ()):
        if target_end <= t <= decay_cap:
            merged_rms[t] = max(merged_rms.get(t, 0.0), float(v))
    for t in sorted(merged_rms):
        if merged_rms[t] > 0.15:
            target_end = min(decay_cap, max(target_end, t))
        else:
            break

    out[-1] = (last_a, max(cur_end, target_end))
    return [(quantize_60(a), quantize_60(b)) for a, b in out if quantize_60(b) > quantize_60(a)]


def rebase_captions(
    words: list[tuple[int, float, float, str]],
    segments: list[tuple[float, float]],
    fixes: list[dict] | None = None,
) -> list[dict]:
    """Map surviving Whisper words inside kept segments onto 0.0s stitched timeline (0.00s drift)."""
    fixes_map: dict[int, str] = {}
    for f in (fixes or ()):
        if isinstance(f, dict) and "i" in f:
            try:
                fixes_map[int(f["i"])] = str(f.get("t", ""))
            except (TypeError, ValueError):
                continue

    rebased: list[dict] = []
    offset = 0.0
    for seg_idx, (sa, sb) in enumerate(segments):
        seg_len = max(0.0, float(sb) - float(sa))
        for i, t0, t1, w in sorted(words, key=lambda x: x[1]):
            mid = (float(t0) + float(t1)) / 2.0
            if not (sa <= mid < sb):
                continue
            raw_tok = fixes_map.get(int(i), w)
            if not str(raw_tok).strip():
                # Explicit deletion (t="")
                continue
            # Local Devanagari/Urdu -> Roman fallback BEFORE ASCII safety net (never drops words!).
            clean_tok = hinglish_captions.sanitize_ascii_roman(raw_tok)
            if not clean_tok:
                continue
            rs = offset + max(0.0, float(t0) - float(sa))
            re = offset + min(seg_len, max(float(t0) - float(sa) + 0.05, float(t1) - float(sa)))
            if re - rs < 0.01:
                continue
            rebased.append({
                "start": round(rs, 3),
                "end": round(re, 3),
                "text": clean_tok,
                "seg_idx": seg_idx,
            })
        offset += seg_len
    return rebased


def chunk_captions(
    rebased_words: list[dict],
    *,
    max_words: int = 3,
    max_gap: float = 0.4,
) -> list[list]:
    """Group rebased words into punchy 2-3 word chunks; never cross jump-cut boundaries or >0.4s gaps."""
    groups: list[list[dict]] = []
    for w in rebased_words:
        if not groups:
            groups.append([w])
            continue
        cur = groups[-1]
        prev = cur[-1]
        if (
            w["seg_idx"] != prev["seg_idx"]
            or len(cur) >= int(max_words)
            or (w["start"] - prev["end"]) > float(max_gap)
        ):
            groups.append([w])
        else:
            cur.append(w)
    out = []
    for g in groups:
        txt = " ".join(x["text"] for x in g).strip()
        if txt:
            out.append([round(g[0]["start"], 3), round(g[-1]["end"], 3), 0, txt])
    return out


def _source_to_output_time(src_t: float, segments: list[tuple[float, float]]) -> float | None:
    offset = 0.0
    for sa, sb in segments:
        if sa - 0.05 <= src_t <= sb + 0.05:
            return round(offset + max(0.0, min(sb - sa, src_t - sa)), 3)
        offset += max(0.0, sb - sa)
    return None


def resolve_unit_sfx(
    raw_sfx: list[dict] | None,
    units_by_id: dict[str, dict],
    segments: list[tuple[float, float]],
    game_rms: list[tuple[float, float]] = (),
    *,
    min_gap: float = 2.0,
    max_sfx: int = 4,
) -> list[dict]:
    """Resolve Gemini unit-anchored SFX into stitched output time + crisp jump-cut whooshes only."""
    events: list[dict] = []
    for item in (raw_sfx or ()):
        if not isinstance(item, dict):
            continue
        uid = str(item.get("u") or "").strip()
        u = units_by_id.get(uid)
        if not u:
            continue
        anchor = str(item.get("anchor") or "impact").strip().lower()
        name = str(item.get("name") or "").strip().lower()
        if anchor == "cut":
            src_t = float(u["start"])
        else:
            _, peak_t = _energy_stats(game_rms, float(u["start"]), float(u["end"]))
            src_t = peak_t
        out_t = _source_to_output_time(src_t, segments)
        if out_t is None:
            continue
        norm = audio_mix.normalize_sfx_event({"time": out_t, "sfx": name})
        if norm is not None:
            events.append(norm)

    events.sort(key=lambda e: e["relative_sec"])
    final: list[dict] = []
    for ev in events:
        if len(final) >= max_sfx:
            break
        if final and ev["relative_sec"] - final[-1]["relative_sec"] < float(min_gap):
            continue
        final.append(ev)

    # Auto-inject crisp opening hook whoosh at 0.05s if nothing already sits within 1.5s.
    total_dur = _total_dur(segments)
    if total_dur >= 1.0 and len(final) < max_sfx and all(abs(e["relative_sec"] - 0.05) >= 1.5 for e in final):
        final.append({"relative_sec": 0.05, "category": "transitions", "cue": "whoosh"})

    # Auto-inject crisp whoosh at non-contiguous jump-cut boundaries (if no SFX within 1.5s).
    offset = 0.0
    for idx in range(len(segments) - 1):
        offset += segments[idx][1] - segments[idx][0]
        if len(final) >= max_sfx:
            break
        cut_t = round(max(0.0, offset - 0.08), 3)
        if all(abs(e["relative_sec"] - cut_t) >= 1.5 for e in final):
            final.append({"relative_sec": cut_t, "category": "transitions", "cue": "whoosh"})

    # Re-sort and re-enforce min_gap cleanly.
    deduped: list[dict] = []
    for ev in sorted(final, key=lambda e: e["relative_sec"]):
        if len(deduped) >= max_sfx:
            break
        if deduped and ev["relative_sec"] - deduped[-1]["relative_sec"] < float(min_gap):
            continue
        deduped.append(ev)
    return deduped


def plan_short(
    reply: dict,
    units: list[dict],
    words: list[tuple[int, float, float, str]],
    mic_rms: list[tuple[float, float]] = (),
    game_rms: list[tuple[float, float]] = (),
    runs: list[dict] = (),
    *,
    source_path: Path | str | None = None,
    game: str = "Gameplay",
) -> dict:
    """Turn Gemini's Unit-ID reply into a frame-quantized, zero-drift render plan."""
    if not isinstance(reply, dict):
        return {"decision": "REJECT", "reason": "Reply was not a JSON object"}
    decision = str(reply.get("decision") or "").strip().upper()
    if decision != "APPROVE":
        return {"decision": "REJECT", "reason": str(reply.get("reason") or "Rejected by editor")}

    hook_raw = hinglish_captions.sanitize_ascii_roman(reply.get("hook") or "")
    if not 3 <= len(hook_raw.split()) <= 6 or hook_raw.lower().strip("!?., ") in BANNED_HOOKS:
        return {"decision": "REJECT", "reason": f"Missing or banned generic hook: {hook_raw!r}"}

    climax_id = str(reply.get("climax_unit") or "").strip()
    payoff_id = str(reply.get("payoff_end_unit") or "").strip()
    kept_units = fit_budget(units, reply.get("keep") or [], climax_id, payoff_id)
    if not kept_units:
        return {"decision": "REJECT", "reason": "No valid kept units after climax-protected budgeting"}

    raw_segs = _merge_kept_units(kept_units)
    segs = extend_tail(raw_segs, words, mic_rms, game_rms, runs)
    total_dur = round(_total_dur(segs), 3)
    min_floor = env_config.short_min_seconds()
    if total_dur > 48 or any(a < units[0]["start"] - .009 or b > units[-1]["end"] + .009 for a, b in segs):
        return {"decision": "REJECT", "reason": "Edit exceeds source or duration limits"}
    if total_dur < min_floor:
        return {"decision": "REJECT", "reason": f"Planned duration {total_dur:.2f}s below floor {min_floor:.1f}s"}

    rebased = rebase_captions(words, segs, reply.get("fixes") or [])
    captions = chunk_captions(rebased)
    units_by_id = {u["id"]: u for u in units}
    sfx_events = (resolve_unit_sfx(reply["sfx"], units_by_id, segs, game_rms, max_sfx=3)
                  if reply.get("sfx") else [])

    cuts = [
        {
            "path": str(source_path) if source_path else "",
            "start": a,
            "end": b,
            "x": 960,
            "y": 540,
            "mix": [(0, 0.72), (1, 1.35)],
        }
        for a, b in segs
    ]

    return {
        "decision": "APPROVE",
        "reason": str(reply.get("reason") or ""),
        "game": game,
        "climax_unit": climax_id,
        "payoff_end_unit": payoff_id,
        "kept_unit_ids": [u["id"] for u in kept_units],
        "segments": segs,
        "cuts": cuts,
        "duration": total_dur,
        "hook": hook_raw,
        "youtube_title": hinglish_captions.sanitize_ascii_roman(reply.get("youtube_title") or hook_raw)[:54],
        "youtube_description": str(reply.get("youtube_description") or "").strip(),
        "captions": captions,
        "sfx_events": sfx_events,
        "pre_rebased": True,
    }
