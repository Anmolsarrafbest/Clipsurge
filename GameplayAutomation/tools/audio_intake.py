"""Stage 0: Pre-transcription audio intake & ASR conditioning (0 LLM tokens)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TMP_CACHE = ROOT / "data" / "cache" / "tmp"
SILENT_MAX_DB = -48.0
QUIET_MAX_DB = -18.0
QUIET_MEAN_DB = -34.0
HOT_MAX_DB = -0.5
HOT_MEAN_DB = -14.0
MAX_AUTO_GAIN_DB = 16.0
TARGET_PEAK_DB = -18.0
TARGET_MEAN_DB = -28.0


def _sample_windows(video_dur: float, sample_count: int, sample_sec: float) -> list[tuple[float, float]]:
    dur = max(0.0, float(video_dur))
    if dur <= 0.0:
        return []
    win = min(float(sample_sec), dur)
    count = max(1, min(int(sample_count), max(1, int(dur // max(1.0, win)))))
    if count == 1 or dur <= win:
        return [(0.0, win)]
    span = dur - win
    return [(round(span * (i / (count - 1)), 2), round(win, 2)) for i in range(count)]


def _volumedetect_window(source: Path, stream_idx: int, start: float, dur: float) -> tuple[float | None, float | None]:
    err = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostdin",
            "-ss", f"{start:.2f}", "-t", f"{dur:.2f}",
            "-i", str(source),
            "-map", f"0:a:{stream_idx}",
            "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=30,
    ).stderr
    m_mean = re.search(r"mean_volume:\s*([-\d.]+|-inf)\s*dB", err)
    m_max = re.search(r"max_volume:\s*([-\d.]+|-inf)\s*dB", err)

    def _parse(match):
        if not match:
            return None
        val = match.group(1)
        return -91.0 if val == "-inf" else float(val)

    return _parse(m_mean), _parse(m_max)


def classify_stream(mean_db: float, max_db: float) -> tuple[str, float]:
    """Classify an audio stream and compute bounded recommended gain (never boosts silent)."""
    if max_db < SILENT_MAX_DB:
        return "silent", 0.0
    if max_db >= HOT_MAX_DB and mean_db > HOT_MEAN_DB:
        return "hot", 0.0
    if max_db < QUIET_MAX_DB or mean_db < QUIET_MEAN_DB:
        if max_db < QUIET_MAX_DB:
            raw_gain = TARGET_PEAK_DB - max_db
        else:
            raw_gain = TARGET_MEAN_DB - mean_db
        return "quiet", round(min(MAX_AUTO_GAIN_DB, max(0.0, raw_gain)), 1)
    return "ok", 0.0


def inspect_recording_audio(
    source_path: Path | str,
    *,
    sample_count: int = 8,
    sample_sec: float = 15.0,
) -> dict:
    """Inspect all audio streams via ffprobe + fast sampled volumedetect (<5s on 3-4h files)."""
    source = Path(source_path)
    if not source.is_file():
        return {
            "usable_for_shorts": False,
            "has_live_audio": False,
            "video_duration": 0.0,
            "streams": [],
            "warnings": [],
            "block_reason": f"Source file missing: {source}",
        }
    try:
        info = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(source)],
            timeout=30,
        ))
    except Exception as exc:
        return {
            "usable_for_shorts": False,
            "has_live_audio": False,
            "video_duration": 0.0,
            "streams": [],
            "warnings": [],
            "block_reason": f"ffprobe failed ({type(exc).__name__})",
        }

    fmt_dur = float((info.get("format") or {}).get("duration") or 0.0)
    vstream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    video_dur = float(vstream.get("duration") or fmt_dur) if vstream else fmt_dur
    astreams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not astreams:
        return {
            "usable_for_shorts": False,
            "has_live_audio": False,
            "video_duration": round(video_dur, 3),
            "streams": [],
            "warnings": [],
            "block_reason": "No audio streams found",
        }

    sync_limit = 5.0 if video_dur > 60.0 else 1.5
    windows = _sample_windows(video_dur, sample_count, sample_sec)
    warnings: list[str] = []
    streams_out: list[dict] = []

    for a_idx, s in enumerate(astreams):
        a_dur = float(s.get("duration") or fmt_dur)
        drift = abs(a_dur - video_dur)
        av_sync_ok = drift <= sync_limit
        if not av_sync_ok:
            warnings.append(
                f"Audio stream {a_idx} duration ({a_dur:.1f}s) differs from video ({video_dur:.1f}s) by {drift:.1f}s"
            )

        means, maxes = [], []
        for ws, wd in windows:
            mn, mx = _volumedetect_window(source, a_idx, ws, wd)
            if mn is not None:
                means.append(mn)
            if mx is not None:
                maxes.append(mx)
        mean_db = round(sum(means) / len(means), 1) if means else -91.0
        max_db = round(max(maxes), 1) if maxes else -91.0
        cls, gain = classify_stream(mean_db, max_db)
        if cls == "silent":
            warnings.append(f"Audio stream {a_idx} is silent (max {max_db:.1f} dB)")
        elif cls == "quiet":
            warnings.append(f"Audio stream {a_idx} is quiet (mean {mean_db:.1f} dB, peak {max_db:.1f} dB; +{gain:.1f} dB)")
        elif cls == "hot":
            warnings.append(f"Audio stream {a_idx} is hot (mean {mean_db:.1f} dB, peak {max_db:.1f} dB)")

        streams_out.append({
            "index": int(s.get("index", a_idx)),
            "audio_index": a_idx,
            "codec_name": s.get("codec_name"),
            "channels": int(s.get("channels") or 0),
            "sample_rate": int(s.get("sample_rate") or 0),
            "duration": round(a_dur, 3),
            "av_sync_ok": av_sync_ok,
            "mean_volume_db": mean_db,
            "max_volume_db": max_db,
            "classification": cls,
            "recommended_gain_db": gain,
        })

    has_live = any(st["classification"] != "silent" for st in streams_out)
    block_reason = None if has_live else "All audio streams are silent/dead"
    return {
        "usable_for_shorts": has_live,
        "has_live_audio": has_live,
        "video_duration": round(video_dur, 3),
        "streams": streams_out,
        "warnings": warnings,
        "block_reason": block_reason,
    }


def prepare_asr_wav(
    source_path: Path | str,
    stream_index: int,
    out_wav: Path | str | None = None,
    *,
    intake_stream: dict | None = None,
) -> dict:
    """Condition one audio stream into a clean 16 kHz mono WAV for Faster Whisper ASR."""
    source = Path(source_path)
    if intake_stream is None:
        report = inspect_recording_audio(source)
        matches = [st for st in report["streams"] if st["audio_index"] == int(stream_index)]
        intake_stream = matches[0] if matches else {"classification": "ok", "recommended_gain_db": 0.0}

    cls = intake_stream.get("classification", "ok")
    gain_db = float(intake_stream.get("recommended_gain_db") or 0.0)
    if cls == "silent":
        return {"status": "silent", "path": None, "classification": "silent", "gain_db": 0.0}

    if out_wav is None:
        TMP_CACHE.mkdir(parents=True, exist_ok=True)
        fd, raw_path = tempfile.mkstemp(prefix="cs-asr-", suffix=".wav", dir=TMP_CACHE)
        os.close(fd)
        target = Path(raw_path)
    else:
        target = Path(out_wav)
        target.parent.mkdir(parents=True, exist_ok=True)

    filters = ["aresample=async=1:first_pts=0", "highpass=f=90", "lowpass=f=7600"]
    if cls == "quiet" and gain_db > 0.0:
        filters += [
            f"volume={min(MAX_AUTO_GAIN_DB, gain_db):.1f}dB",
            "acompressor=threshold=-22dB:ratio=3.0:attack=10:release=140",
            "alimiter=limit=0.92:level=0:latency=1",
        ]
    elif cls == "hot":
        filters.append("alimiter=limit=0.92:level=0:latency=1")

    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-nostdin",
            "-i", str(source),
            "-map", f"0:a:{int(stream_index)}",
            "-af", ",".join(filters),
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(target),
        ],
        check=True, timeout=300,
    )
    return {"status": "ok", "path": str(target), "classification": cls, "gain_db": round(gain_db, 1)}
