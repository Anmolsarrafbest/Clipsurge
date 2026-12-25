"""Optional Track-1 friend-mic cleanup via Demucs + FFmpeg voice restoration.

Safety rules:
- Gated by ENABLE_TRACK1_DEMUCS_CLEANUP (default True).
- Runs ONLY on final approved 15–35s clips (never full recordings).
- Calls torch.cuda.empty_cache() before invoking Demucs so 4 GB RTX 3050 VRAM stays safe.
- Skips cleanly with a warning when `demucs` is not installed.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clipsurge import env_config

MODEL_CACHE = ROOT / "models" / "torch"
HF_CACHE = ROOT / "models" / "huggingface"
TMP_CACHE = ROOT / "data" / "cache" / "tmp"

VOCAL_FILTER = (
    "highpass=f=120,lowpass=f=7500,"
    "equalizer=f=350:t=q:w=1.5:g=-3,"
    "equalizer=f=3000:t=q:w=1.2:g=4.5,"
    "acompressor=threshold=-18dB:ratio=3.5:attack=10:release=120,"
    "loudnorm=I=-16:TP=-1.5"
)
MIN_CLIP_SEC = 15.0
MAX_CLIP_SEC = 35.0


def demucs_available() -> bool:
    return importlib.util.find_spec("demucs") is not None


def _clear_cuda_cache() -> None:
    if importlib.util.find_spec("torch") is None:
        return
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def build_remix_command(
    vocals_wav: Path,
    no_vocals_wav: Path,
    track2_wav: Path | None,
    output_wav: Path,
    *,
    auto_gain_db: float = 0.0,
) -> list[str]:
    """Build FFmpeg command restoring friend vocals, ducking Track-1 background by -5 dB, and remixing Track 2."""
    inputs = ["-i", str(vocals_wav), "-i", str(no_vocals_wav)]
    gain_part = f"volume={min(16.0, max(0.0, float(auto_gain_db))):.1f}dB," if auto_gain_db > 0.0 else ""
    filters = [
        f"[0:a]{gain_part}{VOCAL_FILTER},aresample=48000,aformat=channel_layouts=stereo,asplit[voc][key]",
        "[1:a]aresample=48000,aformat=channel_layouts=stereo[bg_raw]",
        # Duck non-vocal gameplay/noise bed by roughly -5 dB while friend speech is active.
        "[bg_raw][key]sidechaincompress=threshold=0.05:ratio=3:attack=10:release=180:makeup=1:level_sc=1[bg_duck_tmp]",
        "[bg_duck_tmp]volume=-5dB[bg_duck]",
    ]
    if track2_wav and Path(track2_wav).is_file():
        inputs += ["-i", str(track2_wav)]
        filters.append("[2:a]aresample=48000,aformat=channel_layouts=stereo[mic2]")
        filters.append("[voc][bg_duck][mic2]amix=inputs=3:duration=longest:normalize=0,alimiter=limit=0.94:level=0[out]")
    else:
        filters.append("[voc][bg_duck]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.94:level=0[out]")
    return [
        "ffmpeg", "-v", "error", "-y", "-nostdin",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "[out]", "-c:a", "pcm_s16le", "-ar", "48000", str(output_wav),
    ]


def cleanup_track1_clip(
    clip_path: Path,
    duration_sec: float,
    output_wav: Path,
    *,
    track1_index: int = 0,
    track2_index: int | None = 1,
    enabled: bool | None = None,
    demucs_model: str = "htdemucs",
) -> dict:
    """Separate Track 1 on a short approved clip, enhance friend voice, duck bed -5 dB, and remix Track 2."""
    is_on = env_config.demucs_cleanup_enabled(True) if enabled is None else bool(enabled)
    if not is_on:
        return {"status": "skipped", "reason": "ENABLE_TRACK1_DEMUCS_CLEANUP=false"}
    dur = float(duration_sec)
    if not (MIN_CLIP_SEC <= dur <= MAX_CLIP_SEC):
        return {
            "status": "skipped",
            "reason": f"Track-1 Demucs cleanup runs only on {MIN_CLIP_SEC:.0f}-{MAX_CLIP_SEC:.0f}s approved clips (got {dur:.1f}s)",
        }
    if not demucs_available():
        msg = "demucs is not installed; skipping Track-1 cleanup"
        print(f"[audio_cleanup] WARNING: {msg}", file=sys.stderr, flush=True)
        return {"status": "skipped", "reason": msg}

    clip = Path(clip_path)
    out = Path(output_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    _clear_cuda_cache()

    TMP_CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TMP_CACHE, prefix="cs-demucs-") as tmp:
        work = Path(tmp)
        t1_wav = work / "track1.wav"
        t2_wav = work / "track2.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(clip),
             "-map", f"0:a:{int(track1_index)}", "-ar", "44100", "-ac", "2", str(t1_wav)],
            check=True, timeout=120,
        )
        has_t2 = False
        if track2_index is not None:
            proc = subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(clip),
                 "-map", f"0:a:{int(track2_index)}", "-ar", "48000", "-ac", "2", str(t2_wav)],
                check=False, capture_output=True, timeout=120,
            )
            has_t2 = proc.returncode == 0 and t2_wav.is_file()

        sep_dir = work / "sep"
        MODEL_CACHE.mkdir(parents=True, exist_ok=True)
        HF_CACHE.mkdir(parents=True, exist_ok=True)
        demucs_env = {**os.environ, "TORCH_HOME": str(MODEL_CACHE), "HF_HOME": str(HF_CACHE)}
        subprocess.run(
            [sys.executable, "-m", "demucs", "--two-stems=vocals", "--segment", "7", "-n", demucs_model, "-o", str(sep_dir), str(t1_wav)],
            check=True, timeout=600, env=demucs_env,
        )
        vocals = sep_dir / demucs_model / "track1" / "vocals.wav"
        no_vocals = sep_dir / demucs_model / "track1" / "no_vocals.wav"
        if not vocals.is_file() or not no_vocals.is_file():
            raise RuntimeError("Demucs did not produce expected vocals.wav / no_vocals.wav stems")
        cmd = build_remix_command(vocals, no_vocals, t2_wav if has_t2 else None, out)
        subprocess.run(cmd, check=True, timeout=180)
    return {"status": "ok", "output_wav": str(out), "mixed_track2": has_t2}
