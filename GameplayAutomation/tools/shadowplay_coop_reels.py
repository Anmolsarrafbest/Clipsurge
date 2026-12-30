"""2-track NVIDIA ShadowPlay co-op reel builder (local review only, zero uploads).

Separates Track 1 (0:a:0 game+friend) with CUDA Demucs ONLY on short candidate windows
discovered from recovered Track 2 (0:a:1 player mic) using cached faster-whisper-medium.
Keeps voice_analysis.py's strict 3-track gate untouched.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "GameplayAutomation", ROOT / "GameplayAutomation" / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import clipsurge.config  # registers nvidia CUDA DLL dirs
from GameplayAutomation.tools import audio_cleanup, content_modes, split_layout, vertical_renderer

CACHE_ROOT = ROOT / "data" / "cache" / "shadowplay_coop"
OUT_ROOT = ROOT / "exports" / "ShadowPlay-Review"
REACTION_RE = re.compile(
    r"[?!]|भाई|अरे|यार|क्या|कैसे|क्यों|कौन|गाड़ी|गाडी|बच|मर|देख|भाग|रुक|ओह|मस्त|कसम|अबे|बंद|"
    r"bhai|are|yaar|kya|kaise|kyun|kaun|gaadi|bach|mar|dekh|bhaag|ruk|oh|mast|abe|dead|wtf",
    re.I,
)
EXCITEMENT_RE = re.compile(
    r"\b(bhai|arre|are|mar|bacha|bach|bhag|bhaag|oye|oy|gaya|dead|boom|fata|wtf|haha|abey|abe|ruk)\b"
    r"|भाई|अरे|मार|बचा|भाग|ओय|गया|फटा|अबे|रुक|हाहा",
    re.I,
)
MONOTONE_PENALTY_RE = re.compile(
    r"\b(map|waypoint|mark|auto[- ]?drive|driving|straight|walk(?:ing)?|search(?:ing)?|menu|pause|"
    r"inventory|loot(?:ing)?|give\s+up|cling\s+to\s+life|loading|respawn|fast\s+travel|store|shop|"
    r"perk|upgrade|settings?|raasta|chalte|dheere|mission\s+mark|mic\s+cut)\b"
    r"|मैप|मार्क|ऑटो|ड्राइव|रास्ता|धीरे|चलते|स्टोर|शॉप|पॉज|लूट|लोडिंग|रिस्पॉन",
    re.I,
)
ACTION_WEIGHT = 0.50
VOICE_WEIGHT = 0.22
MOTION_WEIGHT = 0.28
STATIC_MOTION_THRESHOLD = 2.2
STATIC_MOTION_PENALTY = 0.45
HOOKS_BY_GAME = {
    "Far Cry 5": [
        "Bhai yeh kya scene hai",
        "Stealth bola tha yaar",
        "Gaadi kiske bharose chhodi",
        "Ek second mein sab khatam",
    ],
    "A Way Out": [
        "Bhai bhaag jaldi yaar",
        "Dost ko chhod ke bhaaga",
        "Plan 2 second mein fail",
        "Ab yahan se niklein kaise",
    ],
}


def _safe_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._")[:80] or "video"


def _clear_vram():
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _extract_wav(video: Path, stream_idx: int, out_wav: Path, *, start: float | None = None, dur: float | None = None) -> Path:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", str(video), "-map", f"0:a:{stream_idx}", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)]
    subprocess.run(cmd, check=True, timeout=600)
    return out_wav


def _video_duration(video: Path) -> float:
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-of", "json", str(video)], timeout=30
    ))
    return float(info["format"]["duration"])


def _transcribe_wav(model, wav: Path, *, offset: float = 0.0) -> list[dict]:
    segs, _ = model.transcribe(
        str(wav),
        language="hi",
        vad_filter=True,
        condition_on_previous_text=False, temperature=0.0,
        repetition_penalty=1.15,
        no_repeat_ngram_size=3,
        vad_parameters={"min_silence_duration_ms": 350, "max_speech_duration_s": 12},
    )
    out = []
    for s in segs:
        txt = (s.text or "").strip()
        if txt:
            out.append({"start": round(s.start + offset, 2), "end": round(s.end + offset, 2), "text": txt})
    return out


def _rank_windows(segments: list[dict], total_dur: float, *, max_picks: int = 2, win_len: float = 24.0,
                  min_spacing_sec: float = 15.0) -> list[dict]:
    """Select top non-overlapping 24s speech-rich reaction windows inside [0, total_dur]."""
    if total_dur < 18.0 or not segments:
        return []
    win_len = min(win_len, total_dur)
    scored = []
    # Anchor windows ~1.5s before each active speech segment
    for seg in segments:
        start = max(0.0, seg["start"] - 1.5)
        end = start + win_len
        if end > total_dur:
            end = total_dur
            start = max(0.0, end - win_len)
        if end - start < 18.0 or end - start > 32.0:
            continue
        in_win = [s for s in segments if s["end"] > start and s["start"] < end]
        if len(in_win) < 2:
            continue
        joined = " ".join(s["text"] for s in in_win)
        words = joined.split()
        if len(words) < 6:
            continue
        hits = len(REACTION_RE.findall(joined))
        exclaim = joined.count("!") + joined.count("?")
        density = min(12, len(words)) * 0.35
        # Avoid intro/outro menus lightly
        pos_bonus = 2.0 if (start > 20.0 and end < total_dur - 15.0) else 0.0
        score = round(hits * 4.5 + exclaim * 2.0 + density + pos_bonus, 2)
        scored.append({"start": round(start, 2), "end": round(end, 2), "score": score, "mic_segments": in_win})

    picks = []
    for cand in sorted(scored, key=lambda x: -x["score"]):
        if all(abs(cand["start"] - p["start"]) >= min_spacing_sec
               and (cand["start"] >= p["end"] + 15.0 or cand["end"] <= p["start"] - 15.0)
               for p in picks):
            picks.append(cand)
            if len(picks) >= max_picks:
                break
    return sorted(picks, key=lambda x: x["start"])


def _stream_rms_stats(video: Path, stream_idx: int, start: float, dur: float) -> tuple[float, float, float] | None:
    """Return (mean_rms, p95_rms, peak) for one short window via fast 8 kHz mono FFmpeg pipe."""
    import numpy as np
    try:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-v", "error", "-nostdin",
                "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.5, dur):.3f}",
                "-i", str(video), "-vn", "-map", f"0:a:{int(stream_idx)}",
                "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
            ],
            timeout=30,
        )
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size < 400:
            return None
        chunk = 800  # 100 ms chunks
        n = pcm.size // chunk
        if n < 2:
            rms = float(np.sqrt(np.mean(pcm ** 2)))
            return (rms, rms, float(np.max(np.abs(pcm))))
        frames = pcm[: n * chunk].reshape(n, chunk)
        rms_arr = np.sqrt(np.mean(frames ** 2, axis=1))
        return (float(np.mean(rms_arr)), float(np.percentile(rms_arr, 95)), float(np.max(np.abs(pcm))))
    except Exception:
        return None


def _baseline_stream_energy(video: Path, stream_idx: int, total_dur: float, *, samples: int = 10) -> tuple[float, float]:
    """Sample evenly spaced 5s chunks to estimate recording baseline (median_rms, median_peak)."""
    import numpy as np
    if total_dur <= 10.0:
        st = _stream_rms_stats(video, stream_idx, 0.0, total_dur)
        return (st[0], st[2]) if st else (0.02, 0.15)
    step = max(5.0, (total_dur - 5.0) / max(1, samples))
    rms_vals, peak_vals = [], []
    for i in range(samples):
        ts = min(total_dur - 5.0, i * step)
        st = _stream_rms_stats(video, stream_idx, ts, 5.0)
        if st:
            rms_vals.append(st[0])
            peak_vals.append(st[2])
    if not rms_vals:
        return (0.02, 0.15)
    return (max(1e-4, float(np.median(rms_vals))), max(1e-3, float(np.median(peak_vals))))


def _visual_motion_score(video: Path, start: float, dur: float) -> float:
    """Return 0-10 visual chaos/motion score from 1 fps 160x90 grayscale frame diffs."""
    import numpy as np
    w, h = 160, 90
    frame_bytes = w * h
    try:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-v", "error", "-nostdin",
                "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(2.0, dur):.3f}",
                "-i", str(video), "-an", "-vf", f"fps=1,scale={w}:{h},format=gray",
                "-f", "rawvideo", "-",
            ],
            timeout=45,
        )
        n = len(raw) // frame_bytes
        if n < 2:
            return 0.0
        frames = np.frombuffer(raw[: n * frame_bytes], dtype=np.uint8).reshape(n, frame_bytes).astype(np.float32)
        diffs = np.mean(np.abs(np.diff(frames, axis=0)), axis=1)
        mean_diff = float(np.mean(diffs))
        p90_diff = float(np.percentile(diffs, 90))
        # Typical static/walking diff ~4-10; driving ~12-20; combat/crash/explosion ~22-55+
        raw_score = (mean_diff * 0.18) + (p90_diff * 0.10)
        return round(max(0.0, min(10.0, raw_score)), 2)
    except Exception:
        return 0.0


def _voice_text_score(text: str) -> float:
    """Return 0-10 excitement score from Hindi/English reaction triggers minus calm-travel penalties."""
    if not text:
        return 0.0
    hits = len(EXCITEMENT_RE.findall(text))
    exclaim = text.count("!") + text.count("?")
    penalties = len(MONOTONE_PENALTY_RE.findall(text))
    score = 2.0 + hits * 1.4 + exclaim * 0.7 - penalties * 1.5
    return round(max(0.0, min(10.0, score)), 2)


def _clamp10(val: float) -> float:
    return round(max(0.0, min(10.0, float(val))), 2)


def score_action_reaction_windows(
    source: Path,
    segments: list[dict],
    total_dur: float,
    *,
    pool_size: int = 30,
    win_len: float = 24.0,
    min_spacing_sec: float = 150.0,
    motion_top_n: int = 15,
    action_fn=None,
    voice_audio_fn=None,
    motion_fn=None,
) -> list[dict]:
    """Build a widely spaced pool and rank windows by Action (S0) + Voice (S1) + Visual Motion."""
    src = Path(source)
    pool = _rank_windows(segments, total_dur, max_picks=pool_size, win_len=win_len, min_spacing_sec=min_spacing_sec)
    if not pool:
        return []
    have_file = src.is_file() and src.stat().st_size > 1000
    base_s0 = _baseline_stream_energy(src, 0, total_dur) if (have_file and action_fn is None) else (0.02, 0.15)
    base_s1 = _baseline_stream_energy(src, 1, total_dur) if (have_file and voice_audio_fn is None) else (0.02, 0.15)

    for cand in pool:
        start, end = float(cand["start"]), float(cand["end"])
        dur = max(1.0, end - start)
        joined = " ".join(s.get("text", "") for s in cand.get("mic_segments") or [])

        # (a) Game Audio Action Score (Stream 0)
        if action_fn is not None:
            a_score = _clamp10(action_fn(cand))
        elif have_file:
            st0 = _stream_rms_stats(src, 0, start, dur)
            if st0:
                rms_ratio = st0[0] / max(base_s0[0], 1e-4)
                peak_ratio = st0[2] / max(base_s0[1], 1e-3)
                # Baseline ~1.0 -> ~3.0; loud combat/explosion ~2x+ -> 7-10
                a_score = _clamp10((rms_ratio - 0.5) * 3.2 + (peak_ratio - 0.7) * 2.4 + (1.0 if st0[2] > 0.45 else 0.0))
            else:
                a_score = 0.0
        else:
            a_score = 0.0

        # (b) Voice Excitement Score (Stream 1 audio spikes + Hindi/English triggers)
        text_sc = _voice_text_score(joined)
        if voice_audio_fn is not None:
            v_score = _clamp10(voice_audio_fn(cand))
        elif have_file:
            st1 = _stream_rms_stats(src, 1, start, dur)
            if st1:
                dyn_ratio = st1[1] / max(st1[0], 1e-4)
                vol_ratio = st1[0] / max(base_s1[0], 1e-4)
                audio_v = _clamp10((vol_ratio - 0.6) * 2.5 + (dyn_ratio - 1.5) * 1.4)
                v_score = _clamp10(0.55 * audio_v + 0.45 * text_sc)
            else:
                v_score = text_sc
        else:
            v_score = text_sc

        cand["action_score"] = a_score
        cand["voice_score"] = v_score
        cand["motion_score"] = 0.0
        cand["_audio_rank"] = round(ACTION_WEIGHT * a_score + VOICE_WEIGHT * v_score, 3)

    # (c) Visual Motion / Chaos Score on top audio-ranked windows only (fast!)
    pool.sort(key=lambda x: (-x["_audio_rank"], x["start"]))
    for cand in pool[:max(0, int(motion_top_n))]:
        start, end = float(cand["start"]), float(cand["end"])
        dur = max(1.0, end - start)
        if motion_fn is not None:
            m_score = _clamp10(motion_fn(cand))
        elif have_file:
            m_score = _visual_motion_score(src, start, dur)
        else:
            m_score = 0.0
        cand["motion_score"] = m_score

    for idx, cand in enumerate(pool):
        total = (
            ACTION_WEIGHT * cand["action_score"]
            + VOICE_WEIGHT * cand["voice_score"]
            + MOTION_WEIGHT * cand["motion_score"]
        )
        # Heavily penalize static menus, map screens, downed screens, and indoor looting
        # once motion scoring actually ran on this window.
        motion_checked = (idx < max(0, int(motion_top_n))) and (have_file or motion_fn is not None)
        if motion_checked and cand["motion_score"] < STATIC_MOTION_THRESHOLD:
            total *= STATIC_MOTION_PENALTY
            cand["static_penalty"] = True
        else:
            cand["static_penalty"] = False
        cand["total_score"] = round(total, 2)
        cand["score"] = cand["total_score"]
        cand.pop("_audio_rank", None)

    pool.sort(key=lambda x: (-x["total_score"], x["start"]))
    return pool


def _run_demucs_on_window(video: Path, start: float, end: float, work_dir: Path) -> Path:
    """Isolate friend vocals (vocals.wav) from Track 1 (0:a:0) on one short window."""
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_t1 = work_dir / "t1.wav"
    clean_friend = work_dir / "friend_vocals.wav"
    if clean_friend.is_file() and clean_friend.stat().st_size > 10_000:
        return clean_friend
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
         "-i", str(video), "-map", "0:a:0", "-ac", "2", "-ar", "44100", str(raw_t1)],
        check=True, timeout=120,
    )
    sep_dir = work_dir / "sep"
    audio_cleanup.MODEL_CACHE.mkdir(parents=True, exist_ok=True)
    audio_cleanup.HF_CACHE.mkdir(parents=True, exist_ok=True)
    demucs_env = {**os.environ, "TORCH_HOME": str(audio_cleanup.MODEL_CACHE), "HF_HOME": str(audio_cleanup.HF_CACHE)}
    subprocess.run(
        [sys.executable, "-m", "demucs", "--two-stems=vocals", "--segment", "7", "-n", "htdemucs",
         "-o", str(sep_dir), str(raw_t1)],
        check=True, timeout=300, env=demucs_env,
    )
    vocals = sep_dir / "htdemucs" / "t1" / "vocals.wav"
    if not vocals.is_file():
        raise RuntimeError(f"Missing Demucs vocals output: {vocals}")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(vocals),
         "-af", audio_cleanup.VOCAL_FILTER, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(clean_friend)],
        check=True, timeout=60,
    )
    raw_t1.unlink(missing_ok=True)
    return clean_friend


def _load_whisper():
    from faster_whisper import WhisperModel
    return WhisperModel("medium", device="cuda", local_files_only=True, compute_type="int8_float16")


def process_videos(items: list[tuple[str, Path, int]]) -> list[dict]:
    """3-phase VRAM-safe pipeline: Whisper(T2) -> Demucs(T1 windows) -> Whisper(friend) -> NVENC render."""
    staged = []
    # Phase 1: Transcribe recovered Track 2 (0:a:1) on all videos with one Whisper load.
    model = _load_whisper()
    try:
        for game, video, max_picks in items:
            if not video.is_file():
                continue
            slug = _safe_slug(video.stem)
            vdir = CACHE_ROOT / slug
            vdir.mkdir(parents=True, exist_ok=True)
            dur = _video_duration(video)
            tx_file = vdir / "mic_transcript.json"
            if tx_file.is_file():
                mic_segs = json.loads(tx_file.read_text("utf-8"))
            else:
                mic_wav = vdir / "mic_t2.wav"
                print(f"[phase1] Extracting & transcribing Track 2: {video.name} ({dur/60:.1f}m)", flush=True)
                _extract_wav(video, 1, mic_wav)
                mic_segs = _transcribe_wav(model, mic_wav)
                tx_file.write_text(json.dumps(mic_segs, ensure_ascii=False, indent=2), "utf-8")
                mic_wav.unlink(missing_ok=True)
            picks = _rank_windows(mic_segs, dur, max_picks=max_picks)
            print(f"[phase1] {video.name}: {len(mic_segs)} mic segs -> {len(picks)} candidate window(s)", flush=True)
            for idx, pick in enumerate(picks, 1):
                staged.append({
                    "game": game, "video": video, "slug": slug, "idx": idx,
                    "start": pick["start"], "end": pick["end"], "score": pick["score"],
                    "mic_segments": pick["mic_segments"], "work_dir": vdir / f"win-{idx:02d}",
                })
    finally:
        del model
        _clear_vram()

    if not staged:
        return []

    # Phase 2: Run Demucs ONLY on short candidate windows of Track 1 (0:a:0).
    for item in staged:
        print(f"[phase2] Demucs Track 1 window: {item['slug']} #{item['idx']} ({item['start']:.1f}-{item['end']:.1f}s)", flush=True)
        item["friend_wav"] = _run_demucs_on_window(item["video"], item["start"], item["end"], item["work_dir"])
    _clear_vram()

    # Phase 3: Transcribe isolated friend vocals with one Whisper load.
    model = _load_whisper()
    try:
        for item in staged:
            fsegs = _transcribe_wav(model, item["friend_wav"])
            item["friend_segments"] = fsegs
            print(f"[phase3] {item['slug']} #{item['idx']}: {len(fsegs)} friend seg(s)", flush=True)
    finally:
        del model
        _clear_vram()

    # Phase 4: Build captions, run game-agnostic split_layout, render borderless 1080x1920 60fps Shorts.
    results = []
    for item in staged:
        s0, e0 = item["start"], item["end"]
        game = item["game"]
        out_dir = OUT_ROOT / _safe_slug(game) / item["slug"]
        out_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = out_dir / f"short-{item['idx']:02d}.mp4"
        out_mp4.unlink(missing_ok=True)

        caps = []
        for s in item["mic_segments"]:
            lo, hi = max(0.0, s["start"] - s0), min(e0 - s0, s["end"] - s0)
            if hi - lo >= 0.35:
                caps.append([round(lo, 2), round(hi, 2), 0, s["text"]])
        for s in item["friend_segments"]:
            lo, hi = max(0.0, s["start"]), min(e0 - s0, s["end"])
            if hi - lo >= 0.35:
                caps.append([round(lo, 2), round(hi, 2), 1, s["text"]])
        caps.sort(key=lambda c: c[0])
        for prev, cur in zip(caps, caps[1:]):
            prev[1] = min(prev[1], cur[0])
        caps = [c for c in caps if c[1] - c[0] >= 0.25]

        # Track 2 already recovered +16 dB -> balanced gain (not legacy 5.9x).
        raw_cuts = [{"path": str(item["video"]), "start": s0, "end": e0, "x": 960, "y": 540, "mix": [(0, 0.72), (1, 1.35)]}]
        cuts = split_layout.expand_cuts_by_layout(raw_cuts)
        hooks = HOOKS_BY_GAME.get(game, ["Bhai yeh kya scene hai"])
        hook = hooks[(item["idx"] + int(s0)) % len(hooks)]
        print(f"[phase4] Rendering {out_mp4} (layouts={[c['layout'] for c in cuts]})", flush=True)
        dur = vertical_renderer.render(cuts, out_mp4, content_modes.COOP, hook, caps)
        rec = {
            "game": game, "source": str(item["video"]), "output": str(out_mp4),
            "start": s0, "end": e0, "duration": round(dur, 2), "score": item["score"],
            "layouts": [c["layout"] for c in cuts], "hook": hook,
            "mic_lines": len(item["mic_segments"]), "friend_lines": len(item["friend_segments"]),
        }
        results.append(rec)
        print(f"[phase4] DONE {out_mp4.name} | {dur:.2f}s | {out_mp4.stat().st_size/1024/1024:.2f} MB", flush=True)

    summary_file = OUT_ROOT / "review_summary.json"
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    summary_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
    return results


def main():
    items = [
        ("Far Cry 5", Path(r"E:\Gaming Videos\Far Cry 5\Far Cry 5 2026.12.23 - 22.32.17.01.mp4"), 1),
        ("Far Cry 5", Path(r"E:\Gaming Videos\Far Cry 5\Far Cry 5 2026.12.23 - 22.56.22.02.mp4"), 2),
        ("Far Cry 5", Path(r"E:\Gaming Videos\Far Cry 5\Far Cry 5 2026.12.22 - 23.12.59.01.mp4"), 2),
        ("A Way Out", Path(r"E:\Gaming Videos\A Way Out\A Way Out 2026.12.21 - 22.07.04.02.mp4"), 2),
    ]
    res = process_videos(items)
    print(f"ALL DONE: {len(res)} local review Short(s) rendered under {OUT_ROOT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
