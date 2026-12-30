"""Phase 1: Anti-boring 1-Hz moment discovery, multimodal triage helpers, duplicate overlap guard,
and diversity-aware daily Shorts queue picker (zero TensorFlow dependency)."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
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


SIGNAL_CACHE_DIR = _ROOT / "data" / "cache" / "signals"
SIGNAL_CACHE_VERSION = 2
DEFAULT_TMP_DIR = _ROOT / "data" / "cache" / "tmp"


# ---------------------------------------------------------------------------
# A. Local anti-boring 1-Hz features (5-min low-percentile surprise + chunking)
# ---------------------------------------------------------------------------
def surprise(x, *, win: int = 300, q: float = 40.0) -> np.ndarray:
    """Rolling low-percentile (default 300s, q=40) + MAD baseline so long fights stay elevated."""
    arr = np.asarray(x, dtype=np.float32)
    n = arr.size
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    half = max(1, int(win) // 2)
    g_std = float(np.std(arr))
    out = np.zeros(n, dtype=np.float32)
    for t in range(n):
        lo = max(0, t - half)
        hi = min(n, t + half + 1)
        window = arr[lo:hi]
        base = float(np.percentile(window, q))
        mad = float(np.median(np.abs(window - base)))
        denom = max(1.4826 * mad, 0.25 * g_std, 1e-6)
        out[t] = (arr[t] - base) / denom / 4.0
    return np.clip(out, 0.0, 1.0)


def _raw_onset_flux(pcm_16k, *, sr: int = 16000) -> np.ndarray:
    """Unnormalized per-second spectral-flux mean (pure numpy FFT)."""
    pcm = np.asarray(pcm_16k, dtype=np.float32).ravel()
    n_sec = pcm.size // sr
    if n_sec <= 0:
        return np.zeros(0, dtype=np.float32)
    n_fft = 512
    hop = 256
    window = np.hanning(n_fft).astype(np.float32)
    per_sec = np.zeros(n_sec, dtype=np.float32)
    for s in range(n_sec):
        seg = pcm[s * sr:(s + 1) * sr]
        n_frames = max(0, (seg.size - n_fft) // hop + 1)
        if n_frames < 2:
            continue
        frames = np.stack([seg[i * hop:i * hop + n_fft] * window for i in range(n_frames)], axis=0)
        mag = np.abs(np.fft.rfft(frames, axis=1))
        flux = np.sum(np.maximum(0.0, mag[1:] - mag[:-1]), axis=1)
        per_sec[s] = float(np.mean(flux))
    return per_sec


def _raw_rms(pcm_16k, *, sr: int = 16000) -> np.ndarray:
    pcm = np.asarray(pcm_16k, dtype=np.float32).ravel()
    n_sec = pcm.size // sr
    if n_sec <= 0:
        return np.zeros(0, dtype=np.float32)
    return np.sqrt(np.mean(pcm[:n_sec * sr].reshape(n_sec, sr) ** 2, axis=1)).astype(np.float32)


def onset_density(pcm_16k, *, sr: int = 16000) -> np.ndarray:
    """Sharp spectral-flux audio transients per second (pure numpy FFT, captures gunfire/crashes)."""
    return surprise(_raw_onset_flux(pcm_16k, sr=sr))


def loudness_surprise(pcm_16k, *, sr: int = 16000) -> np.ndarray:
    """Per-second RMS normalized via rolling low-percentile + MAD surprise()."""
    return surprise(_raw_rms(pcm_16k, sr=sr))


def silero_speech_per_sec(pcm_16k, *, sr: int = 16000) -> np.ndarray:
    """CPU-safe Silero VAD speech fraction per second via faster_whisper.vad (zero extra VRAM)."""
    pcm = np.asarray(pcm_16k, dtype=np.float32).ravel()
    n_sec = pcm.size // sr
    if n_sec <= 0:
        return np.zeros(0, dtype=np.float32)
    out = np.zeros(n_sec, dtype=np.float32)
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        ts_list = get_speech_timestamps(pcm, VadOptions(min_silence_duration_ms=250), sampling_rate=sr)
        for seg in ts_list:
            a = int(seg["start"]) / sr
            b = int(seg["end"]) / sr
            for s in range(max(0, int(a)), min(n_sec, int(np.ceil(b)))):
                ov = min(b, s + 1.0) - max(a, float(s))
                if ov > 0:
                    out[s] = min(1.0, out[s] + ov)
    except Exception:
        # Clean energy-only fallback if Silero cannot run in a minimal environment.
        rms = np.sqrt(np.mean(pcm[:n_sec * sr].reshape(n_sec, sr) ** 2, axis=1))
        thr = max(0.015, float(np.percentile(rms, 60)))
        out = (rms > thr).astype(np.float32)
    return out


def yamnet_tags_optional(pcm_16k, *, enabled: bool | None = None, model_path: Path | None = None) -> dict[str, np.ndarray]:
    """Optional CPU-only onnxruntime YAMNet hook (disabled by default; zero TensorFlow dependency)."""
    pcm = np.asarray(pcm_16k, dtype=np.float32).ravel()
    n_sec = max(0, pcm.size // 16000)
    zeros = np.zeros(n_sec, dtype=np.float32)
    use_it = env_config.use_yamnet_onnx(False) if enabled is None else bool(enabled)
    if not use_it or n_sec == 0:
        return {"gun": zeros.copy(), "laugh": zeros.copy(), "engine": zeros.copy()}
    mpath = Path(model_path) if model_path else (_ROOT / "models" / "yamnet" / "yamnet.onnx")
    if not mpath.is_file():
        return {"gun": zeros.copy(), "laugh": zeros.copy(), "engine": zeros.copy()}
    try:
        import onnxruntime as ort
        _ = ort.InferenceSession(str(mpath), providers=["CPUExecutionProvider"])
        # Placeholder hook: returns zeros until user supplies labeled ONNX class map.
    except Exception:
        pass
    return {"gun": zeros.copy(), "laugh": zeros.copy(), "engine": zeros.copy()}


def _raw_screen_features(frames: np.ndarray, *, killfeed_roi=None, fps: float = 2.0) -> dict[str, np.ndarray]:
    """Unnormalized per-second red, killfeed, and motion arrays (safe to concatenate across 5-min chunks)."""
    if frames.ndim != 4 or len(frames) == 0:
        empty = np.zeros(0, dtype=np.float32)
        return {"red": empty, "killfeed": empty, "motion": empty}
    n, h, w, _ = frames.shape
    f = frames.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    by = max(1, int(round(h * 0.12)))
    bx = max(1, int(round(w * 0.12)))
    border = np.zeros((h, w), dtype=bool)
    border[:by, :] = True
    border[-by:, :] = True
    border[:, :bx] = True
    border[:, -bx:] = True
    red_mask = (r > 90.0) & (r > 1.6 * g) & (r > 1.6 * b)
    red_f = np.mean(red_mask[:, border], axis=1)

    luma = 0.299 * r + 0.587 * g + 0.114 * b
    mot_f = np.zeros(n, dtype=np.float32)
    kf_f = np.zeros(n, dtype=np.float32)
    for i in range(1, n):
        mot_f[i] = float(np.mean(np.abs(luma[i] - luma[i - 1])))
        if killfeed_roi is not None:
            x0, y0, x1, y1 = killfeed_roi
            if max(x0, y0, x1, y1) <= 1.0:
                rx0, ry0, rx1, ry1 = int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)
            else:
                rx0, ry0, rx1, ry1 = int(x0), int(y0), int(x1), int(y1)
            roi_cur = luma[i, ry0:ry1, rx0:rx1]
            roi_prev = luma[i - 1, ry0:ry1, rx0:rx1]
            if roi_cur.size:
                kf_f[i] = float(np.mean((roi_cur > 200.0) & (roi_cur - roi_prev > 40.0)))

    step = max(1, int(round(fps)))
    n_sec = max(1, (n + step - 1) // step)
    red_s = np.array([np.max(red_f[s * step:(s + 1) * step]) for s in range(n_sec)], dtype=np.float32)
    kf_s = np.array([np.max(kf_f[s * step:(s + 1) * step]) for s in range(n_sec)], dtype=np.float32)
    mot_s = np.array([np.mean(mot_f[s * step:(s + 1) * step]) for s in range(n_sec)], dtype=np.float32)
    return {"red": red_s, "killfeed": kf_s, "motion": mot_s}


def screen_features(frames_2fps: np.ndarray, *, killfeed_roi=None, fps: float = 2.0) -> dict[str, np.ndarray]:
    """Compute 1-Hz red vignette, killfeed text activity, and motion_surprise from 160x90 RGB frames."""
    raw = _raw_screen_features(frames_2fps, killfeed_roi=killfeed_roi, fps=fps)
    n_sec = raw["red"].size
    if n_sec == 0:
        return raw
    return {
        "red": surprise(raw["red"]),
        "killfeed": surprise(raw["killfeed"]) if killfeed_roi is not None else np.zeros(n_sec, dtype=np.float32),
        "motion": surprise(raw["motion"]),
    }


# ---------------------------------------------------------------------------
# B. Multi-evidence moment_score() (2-track co-op vs 1-track solo + kill-streak)
# ---------------------------------------------------------------------------
def _near(arr: np.ndarray, back: int, fwd: int) -> np.ndarray:
    n = arr.size
    if n == 0:
        return arr
    out = np.zeros(n, dtype=np.float32)
    for t in range(n):
        out[t] = float(np.max(arr[max(0, t - back):min(n, t + fwd + 1)]))
    return out


def _align(arr, n: int) -> np.ndarray:
    if arr is None:
        return np.zeros(n, dtype=np.float32)
    a = np.asarray(arr, dtype=np.float32).ravel()
    if a.size == n:
        return a
    out = np.zeros(n, dtype=np.float32)
    out[:min(n, a.size)] = a[:min(n, a.size)]
    return out


def moment_score(
    *,
    onset_s,
    friend_speech=None,
    mic_loud_s=None,
    mic_speech=None,
    red=None,
    killfeed=None,
    motion_s=None,
    gun=None,
    laugh=None,
    engine=None,
    has_mic: bool = True,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Compute per-second anti-boring moment score with separate 2-track vs 1-track rules."""
    n = len(onset_s)
    if n == 0:
        z = np.zeros(0, dtype=np.float32)
        return z, {"game": z, "voice": z, "screen": z, "killfeed": z, "friend_speech": z}

    onset_a = _align(onset_s, n)
    fs_a = _align(friend_speech, n)
    ml_a = _align(mic_loud_s, n)
    ms_a = _align(mic_speech, n)
    red_a = _align(red, n)
    kf_a = _align(killfeed, n)
    mot_a = _align(motion_s, n)
    gun_a = _align(gun, n)
    laugh_a = _align(laugh, n)
    eng_a = _align(engine, n)

    game = np.clip(onset_a * (1.0 - 0.8 * fs_a) + 0.4 * gun_a - 0.6 * eng_a * onset_a, 0.0, 1.0)
    voice = np.clip(ml_a * ms_a + 0.5 * laugh_a, 0.0, 1.0)
    g_n = _near(game, back=2, fwd=2)
    v_n = _near(voice, back=1, fwd=5)
    # Gate killfeed by game >= 0.3 (blocks sky/HUD glare false positives) & discount motion by engine.
    feed_gated = np.where(g_n >= 0.3, kf_a, 0.0).astype(np.float32)
    mot_disc = mot_a * (1.0 - 0.6 * eng_a)
    screen = np.clip(np.maximum.reduce([feed_gated, red_a, 0.55 * mot_disc]), 0.0, 1.0)
    s_n = _near(screen, back=2, fwd=2)
    f_n = _near(feed_gated, back=2, fwd=2)
    on_n = _near(onset_a, back=1, fwd=1)
    mot_n = _near(mot_a, back=1, fwd=1)

    scores = np.zeros(n, dtype=np.float32)
    for t in range(n):
        anchor_ok = max(float(g_n[t]), float(v_n[t]), float(f_n[t])) >= 0.5
        if has_mic:
            ch = sorted((float(g_n[t]), float(v_n[t]), float(s_n[t])), reverse=True)
            if anchor_ok and ch[1] >= 0.5:
                # Include weighted 3rd channel so true 3-signal moments outrank saturated 2-signal ties.
                scores[t] = ch[0] + ch[1] + 0.35 * ch[2]
        else:
            strong_solo = (
                f_n[t] >= 0.6
                or red_a[t] >= 0.75
                or (g_n[t] >= 0.85 and mot_disc[t] >= 0.35)
            )
            if (anchor_ok and g_n[t] >= 0.5 and s_n[t] >= 0.45) or strong_solo:
                scores[t] = max(float(g_n[t] + s_n[t]), float(max(g_n[t], s_n[t])))

        # Non-combat crash/fail rescue rule (both modes): sudden loud impact + sudden camera shake/crash.
        if on_n[t] >= 0.8 and mot_n[t] >= 0.8:
            scores[t] = max(scores[t], 1.1)

        # Kill-streak override (both modes): >=3 killfeed hits (>0.5) inside any 10s rolling window.
        kf_hits = int(np.sum(kf_a[max(0, t - 9):t + 1] > 0.5))
        if kf_hits >= 3:
            scores[t] = max(scores[t], 1.5)

    return scores, {
        "game": g_n,
        "voice": v_n,
        "screen": s_n,
        "killfeed": feed_gated,
        "friend_speech": fs_a,
    }


# ---------------------------------------------------------------------------
# C. Uncapped clustering + recursive >90s long-fight split (peak-55s .. peak+30s)
# ---------------------------------------------------------------------------
def _split_hot_cluster(
    cluster: list[int],
    scores: np.ndarray,
    *,
    max_span: int = 90,
    min_side: int = 45,
) -> list[list[int]]:
    """Recursively split any hot cluster > max_span seconds at its quietest internal dip."""
    if len(cluster) < 2 or (cluster[-1] - cluster[0]) <= max_span:
        return [cluster]
    cands = [
        i for i in range(1, len(cluster))
        if (cluster[i] - cluster[0]) >= min_side and (cluster[-1] - cluster[i]) >= min_side
    ]
    if not cands:
        # Dense cluster with no >=min_side split; cut closest to midpoint to guarantee progress.
        mid = len(cluster) // 2
        return [cluster[:mid], cluster[mid:]]
    best_i = min(
        cands,
        key=lambda i: float(scores[cluster[i]]) - 0.01 * float(cluster[i] - cluster[i - 1]),
    )
    return (
        _split_hot_cluster(cluster[:best_i], scores, max_span=max_span, min_side=min_side)
        + _split_hot_cluster(cluster[best_i:], scores, max_span=max_span, min_side=min_side)
    )


def discover_candidates(
    scores: np.ndarray,
    channels: dict[str, np.ndarray],
    source_duration: float,
    *,
    threshold: float | None = None,
    gap_sec: int = 8,
    max_candidates: int | None = None,
    before_sec: float = 55.0,
    after_sec: float = 30.0,
) -> list[dict]:
    """Cluster hot seconds (>= threshold) with gap <= 8s and split clusters > 90s into distinct fights."""
    thr = env_config.moment_score_threshold() if threshold is None else float(threshold)
    cap = 0 if max_candidates is None else int(max_candidates)
    score_arr = np.asarray(scores, dtype=np.float32)
    hot = [int(t) for t in np.where(score_arr >= thr)[0]]
    if not hot:
        return []
    raw_clusters: list[list[int]] = [[hot[0]]]
    for t in hot[1:]:
        if t - raw_clusters[-1][-1] <= int(gap_sec):
            raw_clusters[-1].append(t)
        else:
            raw_clusters.append([t])

    clusters: list[list[int]] = []
    for cl in raw_clusters:
        clusters.extend(_split_hot_cluster(cl, score_arr, max_span=90, min_side=45))

    dur = max(0.0, float(source_duration))
    cands = []
    for cl in clusters:
        peak_t = max(cl, key=lambda t: float(scores[t]))
        ws = max(0.0, float(peak_t) - float(before_sec))
        we = min(dur, float(peak_t) + float(after_sec))
        if we - ws > 90.0:
            we = min(dur, ws + 90.0)
        cands.append({
            "peak_sec": float(peak_t),
            "start": round(ws, 3),
            "end": round(we, 3),
            "local_score": round(float(scores[peak_t]), 3),
            "game": round(float(channels["game"][peak_t]), 3),
            "voice": round(float(channels["voice"][peak_t]), 3),
            "screen": round(float(channels["screen"][peak_t]), 3),
            "friend_speech": round(float(channels["friend_speech"][peak_t]), 3),
            "total_score": round(float(scores[peak_t]), 3),
        })
    cands.sort(key=lambda c: (-c["local_score"], -(c["game"] + c["voice"] + c["screen"]), c["peak_sec"]))
    if cap > 0:
        cands = cands[:cap]
    for i, c in enumerate(cands):
        c["id"] = f"C{i:02d}"
    return cands


# ---------------------------------------------------------------------------
# C2. 5-minute chunked extraction + shared .npz feature cache (zero double scan)
# ---------------------------------------------------------------------------
def signal_cache_path(video_path: Path | str, *, cache_dir: Path | None = None) -> Path:
    import hashlib
    src = Path(video_path)
    res = src.resolve() if src.exists() else src.absolute()
    st = src.stat()
    key = hashlib.sha256(f"{str(res).casefold()}|{st.st_size}|{st.st_mtime_ns}|v{SIGNAL_CACHE_VERSION}".encode("utf-8")).hexdigest()[:24]
    base = Path(cache_dir) if cache_dir is not None else SIGNAL_CACHE_DIR
    return base / f"{key}.npz"


def _probe_media(source: Path) -> tuple[float, int]:
    import json, subprocess
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(source)],
        timeout=30,
    ))
    dur = float((info.get("format") or {}).get("duration") or 0.0)
    ac = sum(1 for s in info.get("streams", []) if s.get("codec_type") == "audio")
    return dur, ac


def _extract_audio_chunk_pcm(source: Path, stream_idx: int, start_s: float, dur_s: float) -> np.ndarray:
    import subprocess, wave
    DEFAULT_TMP_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DEFAULT_TMP_DIR, prefix="cs-md-a-") as td:
        wav = Path(td) / "c.wav"
        cmd = [
            "ffmpeg", "-v", "error", "-y", "-nostdin",
            "-ss", f"{max(0.0, float(start_s)):.3f}", "-t", f"{max(0.5, float(dur_s)):.3f}",
            "-i", str(source), "-map", f"0:a:{int(stream_idx)}",
            "-af", "aresample=async=1:first_pts=0",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=300)
        if proc.returncode != 0 or not wav.is_file():
            return np.zeros(0, dtype=np.float32)
        with wave.open(str(wav), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _pad_or_trim(arr: np.ndarray, n: int, dtype=np.float32) -> np.ndarray:
    a = np.asarray(arr, dtype=dtype).ravel()
    if a.size == n:
        return a
    out = np.zeros(n, dtype=dtype)
    k = min(n, a.size)
    if k > 0:
        out[:k] = a[:k]
    return out


def extract_or_load_signals(
    video_path: Path | str,
    *,
    has_mic: bool | None = None,
    killfeed_roi=None,
    chunk_sec: float = 300.0,
    cache_dir: Path | None = None,
    force: bool = False,
) -> dict:
    """Chunked 5-min feature extractor with shared .npz cache reused by Shorts & Long-Form."""
    import json
    if __package__:
        from . import clipsurge_edit
    else:
        import clipsurge_edit

    src = Path(video_path)
    cpath = signal_cache_path(src, cache_dir=cache_dir)
    step = max(60, round(chunk_sec))
    if killfeed_roi is not None or step != 300 or has_mic is False:
        import hashlib
        options = json.dumps([killfeed_roi, step, has_mic is False], sort_keys=True)
        suffix = hashlib.sha256(options.encode()).hexdigest()[:12]
        cpath = cpath.with_stem(f"{cpath.stem}-{suffix}")
    if cpath.is_file() and not force:
        try:
            with np.load(cpath, allow_pickle=False) as z:
                meta = json.loads(str(z["meta_json"]))
                cached_has_mic = bool(meta["has_mic"])
                if has_mic is None or bool(has_mic) == cached_has_mic or int(meta["audio_count"]) < 2:
                    dead_runs = json.loads(str(z["dead_runs_json"]))
                    scores = z["scores"].astype(np.float32)
                    channels = {
                        "game": z["ch_game"].astype(np.float32),
                        "voice": z["ch_voice"].astype(np.float32),
                        "screen": z["ch_screen"].astype(np.float32),
                        "killfeed": z["ch_killfeed"].astype(np.float32),
                        "friend_speech": z["ch_friend_speech"].astype(np.float32),
                    }
                    total_dur = float(meta["total_duration"])
                    return {
                        "total_duration": total_dur,
                        "audio_count": int(meta["audio_count"]),
                        "has_mic": cached_has_mic,
                        "action": z["action"].astype(np.float32),
                        "mic_speech": z["mic_speech"].astype(bool),
                        "mic_loud_surprise": z["mic_loud_surprise"].astype(np.float32),
                        "friend_speech": z["friend_speech"].astype(bool),
                        "excited": z["excited"].astype(bool),
                        "energy": z["energy"].astype(np.float32),
                        "scores": scores,
                        "channels": channels,
                        "dead_runs": dead_runs,
                        "candidates": discover_candidates(scores, channels, total_dur),
                        "cache_hit": True,
                        "cache_path": str(cpath),
                    }
        except Exception:
            pass

    total_dur, audio_count = _probe_media(src)
    eff_mic = (audio_count >= 2) if has_mic is None else (bool(has_mic) and audio_count >= 2)
    base_sat = clipsurge_edit.compute_baseline_sat(src, total_dur)

    flux_parts, g_rms_parts, g_sp_parts = [], [], []
    m_rms_parts, m_sp_parts = [], []
    red_parts, kf_parts, mot_parts = [], [], []
    all_runs: list[dict] = []

    previous_frame = None
    t = 0.0
    while t < total_dur:
        d = min(step, total_dur - t)
        grid = int(np.ceil(d))
        g_pcm = _extract_audio_chunk_pcm(src, 0, t, d)
        if len(g_pcm) < max(1, int((d - .25) * 16000)):
            raise ValueError(f"Incomplete audio chunk at {t}s")
        flux_parts.append(_pad_or_trim(_raw_onset_flux(g_pcm), grid))
        g_rms_parts.append(_pad_or_trim(_raw_rms(g_pcm), grid))
        g_sp_parts.append(_pad_or_trim(silero_speech_per_sec(g_pcm), grid))
        del g_pcm
        if eff_mic:
            m_pcm = _extract_audio_chunk_pcm(src, 1, t, d)
            if len(m_pcm) < max(1, int((d - .25) * 16000)):
                raise ValueError(f"Incomplete audio chunk at {t}s")
            m_rms_parts.append(_pad_or_trim(_raw_rms(m_pcm), grid))
            m_sp_parts.append(_pad_or_trim(silero_speech_per_sec(m_pcm), grid))
            del m_pcm

        frames = clipsurge_edit.sample_frames(src, t, t + d, fps=1.0, width=160, height=90)
        if not len(frames) and d >= 1:
            raise ValueError(f"Incomplete video chunk at {t}s")
        if len(frames):
            extended = frames if previous_frame is None else np.concatenate((previous_frame, frames))
            rf = _raw_screen_features(extended, killfeed_roi=killfeed_roi, fps=1.0)
            if previous_frame is not None:
                rf = {key: arr[1:] for key, arr in rf.items()}
            previous_frame = frames[-1:].copy()
            del extended
            red_parts.append(_pad_or_trim(rf["red"], grid))
            kf_parts.append(_pad_or_trim(rf["killfeed"], grid))
            mot_parts.append(_pad_or_trim(rf["motion"], grid))
            all_runs.extend(clipsurge_edit.dead_runs(frames, t, fps=1.0, baseline_sat=base_sat))
        del frames
        t += d

    raw_flux = np.concatenate(flux_parts) if flux_parts else np.zeros(0, dtype=np.float32)
    n = max(1, raw_flux.size, int(total_dur))
    onset_s = surprise(_pad_or_trim(raw_flux, n))
    energy = _pad_or_trim(np.concatenate(g_rms_parts) if g_rms_parts else np.zeros(0, np.float32), n)
    friend_sp_f = _pad_or_trim(np.concatenate(g_sp_parts) if g_sp_parts else np.zeros(0, np.float32), n)
    if eff_mic:
        mic_rms = _pad_or_trim(np.concatenate(m_rms_parts) if m_rms_parts else np.zeros(0, np.float32), n)
        mic_loud_s = surprise(mic_rms)
        mic_sp_f = _pad_or_trim(np.concatenate(m_sp_parts) if m_sp_parts else np.zeros(0, np.float32), n)
    else:
        mic_loud_s = np.zeros(n, dtype=np.float32)
        mic_sp_f = np.zeros(n, dtype=np.float32)

    red = surprise(_pad_or_trim(np.concatenate(red_parts) if red_parts else np.zeros(0, np.float32), n))
    killfeed = (
        surprise(_pad_or_trim(np.concatenate(kf_parts) if kf_parts else np.zeros(0, np.float32), n))
        if killfeed_roi is not None and kf_parts
        else np.zeros(n, dtype=np.float32)
    )
    motion = surprise(_pad_or_trim(np.concatenate(mot_parts) if mot_parts else np.zeros(0, np.float32), n))

    scores, channels = moment_score(
        onset_s=onset_s,
        friend_speech=friend_sp_f,
        mic_loud_s=mic_loud_s,
        mic_speech=mic_sp_f,
        red=red,
        killfeed=killfeed,
        motion_s=motion,
        has_mic=eff_mic,
    )
    action = np.clip(np.maximum(channels["game"], scores * 0.5), 0.0, 1.0).astype(np.float32)
    mic_bool = (mic_sp_f > 0.2).astype(bool)
    friend_bool = (friend_sp_f > 0.2).astype(bool)
    excited = ((mic_loud_s >= 0.5) | (action >= 0.7)).astype(bool)
    cands = discover_candidates(scores, channels, total_dur)

    try:
        cpath.parent.mkdir(parents=True, exist_ok=True)
        meta = {"version": SIGNAL_CACHE_VERSION, "total_duration": round(total_dur, 3), "audio_count": audio_count, "has_mic": eff_mic}
        tmp_npz = cpath.with_suffix(".tmp.npz")
        np.savez_compressed(
            tmp_npz,
            meta_json=np.array(json.dumps(meta)),
            dead_runs_json=np.array(json.dumps(all_runs)),
            scores=scores,
            ch_game=channels["game"],
            ch_voice=channels["voice"],
            ch_screen=channels["screen"],
            ch_killfeed=channels["killfeed"],
            ch_friend_speech=channels["friend_speech"],
            action=action,
            mic_speech=mic_bool,
            mic_loud_surprise=mic_loud_s,
            friend_speech=friend_bool,
            excited=excited,
            energy=energy,
        )
        tmp_npz.replace(cpath)
    except OSError:
        pass

    return {
        "total_duration": round(total_dur, 3),
        "audio_count": audio_count,
        "has_mic": eff_mic,
        "action": action,
        "mic_speech": mic_bool,
        "mic_loud_surprise": mic_loud_s,
        "friend_speech": friend_bool,
        "excited": excited,
        "energy": energy,
        "scores": scores,
        "channels": channels,
        "dead_runs": all_runs,
        "candidates": cands,
        "cache_hit": False,
        "cache_path": str(cpath),
    }


# ---------------------------------------------------------------------------
# D. 5-at-a-time Triage Funnel helpers & duplicate overlap guard
# ---------------------------------------------------------------------------
def build_triage_schema(*, strip_extra: bool = True) -> dict:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["results"],
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["id", "what_happens", "event", "payoff_present", "score"],
                    "properties": {
                        "id": {"type": "string"},
                        "what_happens": {"type": "string"},
                        "event": {
                            "type": "string",
                            "enum": ["combat", "kill_streak", "crash_fail", "funny", "story_beat", "nothing"],
                        },
                        "payoff_present": {"type": "boolean"},
                        "score": {"type": "integer"},
                    },
                },
            }
        },
    }
    if strip_extra:
        def _strip(node):
            if isinstance(node, dict):
                node.pop("additionalProperties", None)
                for v in node.values():
                    _strip(v)
            elif isinstance(node, list):
                for x in node:
                    _strip(x)
        s = copy.deepcopy(schema)
        _strip(s)
        return s
    return schema


TRIAGE_OFFSETS = (-15, -8, -3, 0, 4, 10, 12, 17.5, 23)
LATE_OFFSETS = (0, 5, 10, 14, 16, 18, 20, 22, 24)


def evidence_window(peak, duration):
    start = max(0., peak - 15.)
    return start, min(duration, peak + 25.)


def build_triage_evidence(video_path, candidate, directory, *, duration, late=False):
    """Return an ID-labelled nine-tile image and an aligned mono mix. Never substitute blank tiles."""
    import cv2
    import io
    import subprocess
    import wave

    peak = float(candidate["peak_sec"])
    a, b = evidence_window(peak, duration)
    if b <= a or peak < a or peak >= b:
        raise ValueError("Invalid triage peak")
    base = Path(directory)
    base.mkdir(parents=True, exist_ok=True)
    jpg, wav = base / ("late.jpg" if late else "sheet.jpg"), base / "mix.wav"
    w, h = 384, 216
    if not jpg.is_file() or cv2.imread(str(jpg)) is None:
        canvas = np.empty((3*h, 3*w, 3), np.uint8)
        for i, delta in enumerate(LATE_OFFSETS if late else TRIAGE_OFFSETS):
            ts = min(max(0., duration - .1), max(0., peak + delta))
            pixels = subprocess.check_output([
                "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", f"{ts:.4f}",
                "-i", str(video_path), "-map", "0:v:0", "-frames:v", "1",
                "-vf", f"scale={w}:{h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"
            ], timeout=30)
            frame = np.frombuffer(pixels, np.uint8).reshape(h, w, 3).copy()
            label = f"{candidate['id']} {ts-peak:+g}s"
            cv2.rectangle(frame, (0, 0), (166, 29), (10, 12, 18), -1)
            cv2.putText(frame, label, (6, 22), cv2.FONT_HERSHEY_SIMPLEX,
                        .6, (70, 255, 206), 1, cv2.LINE_AA)
            r, c = divmod(i, 3)
            canvas[r*h:(r+1)*h, c*w:(c+1)*w] = frame
        ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if not ok:
            raise ValueError("Cannot encode triage sheet")
        jpg.write_bytes(buf.tobytes())
    if not wav.is_file():
        align = "aresample=16000:async=1:first_pts=0,aformat=channel_layouts=mono"
        if candidate.get("has_mic", True):
            gain = min(24., max(0., float(candidate.get("mic_gain_db", 0))))
            graph = (f"[0:a:0]{align},volume=0.45[g];[0:a:1]{align},volume={gain}dB[m];"
                     "[g][m]amix=inputs=2:normalize=0,alimiter=limit=0.92:level=0:latency=1[mix]")
        else:
            graph = f"[0:a:0]{align}[mix]"
        pcm = subprocess.check_output([
            "ffmpeg", "-v", "error", "-nostdin", "-ss", str(a), "-t", str(b-a),
            "-i", str(video_path), "-filter_complex", graph, "-map", "[mix]",
            "-ac", "1", "-ar", "16000", "-f", "s16le", "-"
        ], timeout=60)
        if len(pcm) < max(2, int((b-a-.1)*32000)):
            raise ValueError("Short audio read")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(pcm[:round((b-a)*16000)*2])
        wav.write_bytes(buf.getvalue())
    with wave.open(str(wav), "rb") as f:
        if f.getnchannels() != 1 or abs(f.getnframes()/f.getframerate() - (b-a)) > .1:
            raise ValueError("Incomplete cached audio")
    return jpg, wav


def valid_triage(item):
    return (isinstance(item, dict) and type(item.get("score")) is int
            and 0 <= item["score"] <= 10
            and isinstance(item.get("what_happens"), str) and bool(item["what_happens"].strip())
            and item.get("event") in ("combat", "kill_streak", "crash_fail", "funny", "story_beat", "nothing")
            and type(item.get("payoff_present", item.get("payoff_visible"))) is bool)


def winners(
    triage_results: list[dict],
    candidates_by_id: dict[str, dict],
    *,
    min_score: int | None = None,
) -> list[dict]:
    """Forward credible payoffs to editorial review, sorted best first."""
    thr = env_config.triage_min_score() if min_score is None else int(min_score)
    out = []
    for item in triage_results or ():
        if not valid_triage(item):
            continue
        cid = str(item.get("id") or "").strip()
        cand = candidates_by_id.get(cid)
        if not cand:
            continue
        try:
            sc = int(item.get("score", 0))
        except (TypeError, ValueError):
            sc = 0
        event = str(item.get("event") or "nothing").strip().lower()
        payoff = bool(item.get("payoff_present", item.get("payoff_visible", False)))
        merged = {
            **cand,
            "triage_score": sc,
            "event": event,
            "payoff_present": payoff,
            "payoff_visible": payoff,
            "what_happens": str(item.get("what_happens") or "").strip(),
        }
        cand.update(
            triage_score=sc, event=event,
            payoff_present=payoff, payoff_visible=payoff,
            what_happens=merged["what_happens"],
        )
        if sc >= thr and payoff and event != "nothing":
            out.append(merged)
    out.sort(key=lambda x: (-x["triage_score"], -float(x.get("local_score", 0.0)), float(x.get("peak_sec", 0.0))))
    return out


def is_duplicate_overlap(
    candidate_segments: list[tuple[float, float]],
    existing_segments_list: list[list[tuple[float, float]]],
    *,
    max_overlap: float = 0.30,
) -> bool:
    """Return True if candidate timeline overlaps > max_overlap (30%) with any already-approved Short."""
    cand_dur = sum(max(0.0, b - a) for a, b in candidate_segments)
    if cand_dur <= 0:
        return False
    for other in existing_segments_list:
        other_dur = sum(max(0.0, b - a) for a, b in other)
        if other_dur <= 0:
            continue
        ov = 0.0
        for ca, cb in candidate_segments:
            for oa, ob in other:
                ov += max(0.0, min(cb, ob) - max(ca, oa))
        denom = min(cand_dur, other_dur)
        if ov / denom > float(max_overlap):
            return True
    return False


def format_moments_table(candidates: list[dict]) -> str:
    """Diagnostic calibration table for --dump-moments."""
    header = "ID  | Peak    | Local | Game | Voice | Screen | FrSp | Triage | Event       | What Happens"
    sep = "-" * len(header)
    lines = [header, sep]
    for c in candidates:
        pk = float(c.get("peak_sec", 0.0))
        mm, ss = divmod(int(round(pk)), 60)
        ts = f"{mm:02d}:{ss:02d}"
        tr = "-" if c.get("triage_score") is None else f"{int(c['triage_score']):>2d}/10"
        ev = str(c.get("event") or "-")[:11]
        wh = str(c.get("what_happens") or "")[:48]
        lines.append(
            f"{c.get('id', '?'):3s} | {ts:7s} | {c.get('local_score', 0.0):5.2f} | "
            f"{c.get('game', 0.0):4.2f} | {c.get('voice', 0.0):5.2f} | {c.get('screen', 0.0):6.2f} | "
            f"{c.get('friend_speech', 0.0):4.2f} | {tr:6s} | {ev:11s} | {wh}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# E. Diversity-aware daily Shorts queue picker + expiration
# ---------------------------------------------------------------------------
def _age_days(created_raw, now: datetime) -> float:
    if not created_raw:
        return 0.0
    try:
        dt = datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (now.astimezone(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds() / 86400.0)
    except ValueError:
        return 0.0


def pick_short(
    queue: list[dict],
    games_today: set[str] | list[str],
    recent_sources: list[str],
    now: datetime,
    *,
    expire_days: int | None = None,
    keep_min_score: int | None = None,
) -> tuple[dict | None, list[dict]]:
    """Expire stale mediocre Shorts (score < 8 & age > 21d) and pick highest diversity-adjusted value."""
    exp_d = env_config.short_queue_expire_days() if expire_days is None else int(expire_days)
    keep_sc = env_config.short_queue_keep_min_score() if keep_min_score is None else int(keep_min_score)
    today_norm = {str(g).casefold() for g in (games_today or ())}
    recent_6 = [str(s).casefold() for s in list(recent_sources or ())[-6:]]

    expired: list[dict] = []
    live: list[tuple[float, dict]] = []
    for item in queue or ():
        raw_score = item.get("triage_score", item.get("score"))
        sc = float(raw_score or 0)
        age = _age_days(item.get("created_at") or item.get("export_date"), now)
        if raw_score is not None and sc < keep_sc and age > float(exp_d):
            expired.append(item)
            continue
        game_k = str(item.get("game") or "").casefold()
        src_k = str(item.get("source_video") or item.get("source") or "").casefold()
        val = (
            sc
            - 3.0 * (1.0 if game_k in today_norm else 0.0)
            - 1.5 * (recent_6.count(src_k) if src_k else 0)
            + min(2.0, 0.15 * age)
        )
        live.append((val, item))

    if not live:
        return None, expired
    live.sort(key=lambda pair: (-pair[0], -float(pair[1].get("triage_score", pair[1].get("score")) or 0)))
    return live[0][1], expired
