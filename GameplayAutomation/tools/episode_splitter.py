"""Standalone long-form episode splitter, Hindi/English profanity beeper, and scheduled YouTube uploader.

Strictly separate from the Shorts pipeline:
- Never touches vertical_renderer.py, head_shorts_editor.py, run_gameplay.py, away-out-queue.json, or processed.sqlite.
- Never deletes raw source recordings.
- Defaults to local-only dry run; uploads ONLY when --upload is explicitly passed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "GameplayAutomation", ROOT / "GameplayAutomation" / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_OUT_DIR = ROOT / "exports" / "longform_episodes"
DEFAULT_SCHEDULE_FILE = ROOT / "data" / "cache" / "episode_schedule.json"
DEFAULT_TMP_DIR = ROOT / "data" / "cache" / "tmp"
WHISPER_DIR = ROOT / "models" / "whisper"

# Configurable whole-word, case-insensitive Hindi (Devanagari + Roman) & English profanity set.
BAD_WORDS: frozenset[str] = frozenset({
    # English
    "fuck", "fucking", "fucked", "fucker", "motherfucker", "shit", "bullshit", "bitch",
    "bastard", "asshole", "dick", "pussy", "cunt", "rape", "rapist", "whore", "slut",
    # Hindi (Roman)
    "madarchod", "bhenchod", "behenchod", "mc", "bc", "chutiya", "chutiye", "bhosdike",
    "bhosdi", "gandu", "gaandu", "laude", "loda", "lodu", "lund", "randi", "harami",
    "haramkhor", "kamina", "kamine", "sala", "saala", "bkl", "mkc",
    # Hindi (Devanagari)
    "मादरचोद", "बहनचोद", "चूतिया", "चूतिये", "भोसड़ीके", "भोसडीके", "गांडू", "लौड़े",
    "लंड", "रंडी", "हरामी", "हरामखोर", "कमीना", "कमीने", "रेप",
})


def _probe(path: Path) -> tuple[float, int]:
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        timeout=30,
    ))
    dur = float((info.get("format") or {}).get("duration") or 0.0)
    audio_count = sum(1 for s in info.get("streams", []) if s.get("codec_type") == "audio")
    return dur, audio_count


def episode_ranges(total_sec: float, target_minutes: int = 35, min_tail_minutes: int = 10) -> list[tuple[float, float]]:
    """Split total_sec into target_minutes chunks; merge a trailing chunk < min_tail_minutes into the previous episode."""
    total = float(total_sec)
    if total <= 0:
        raise ValueError("Video duration must be positive")
    chunk = max(60.0, float(target_minutes) * 60.0)
    min_tail = max(0.0, float(min_tail_minutes) * 60.0)
    if total <= chunk:
        return [(0.0, round(total, 3))]

    ranges: list[tuple[float, float]] = []
    pos = 0.0
    while pos < total:
        end = min(total, pos + chunk)
        ranges.append((round(pos, 3), round(end, 3)))
        pos = end
    if len(ranges) >= 2 and (ranges[-1][1] - ranges[-1][0]) < min_tail:
        prev_start, _ = ranges[-2]
        ranges[-2] = (prev_start, ranges[-1][1])
        ranges.pop()
    return ranges


def _load_schedule_state(path: Path) -> dict:
    if not path.is_file():
        return {"last_publish_utc": None, "last_episode_by_game": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("last_publish_utc", None)
            data.setdefault("last_episode_by_game", {})
            return data
    except (OSError, ValueError):
        pass
    return {"last_publish_utc": None, "last_episode_by_game": {}}


def _save_schedule_state(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def next_publish_slot(
    schedule_path: Path | None = None,
    *,
    gap_days: int = 3,
    now_utc: datetime | None = None,
    advance: bool = True,
) -> str:
    """Return ISO-8601 UTC string for the next publish slot (first: tomorrow 7:00 PM IST / 13:30 UTC)."""
    spath = Path(schedule_path) if schedule_path is not None else DEFAULT_SCHEDULE_FILE
    state = _load_schedule_state(spath)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    tomorrow_ist = now.astimezone(IST).date() + timedelta(days=1)
    first_slot = datetime(tomorrow_ist.year, tomorrow_ist.month, tomorrow_ist.day, 19, 0, tzinfo=IST).astimezone(timezone.utc)

    last_raw = state.get("last_publish_utc")
    if last_raw:
        last_dt = datetime.fromisoformat(last_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        candidate = max(first_slot, last_dt + timedelta(days=max(1, int(gap_days))))
    else:
        candidate = first_slot

    slot_iso = candidate.isoformat().replace("+00:00", "Z")
    if advance:
        state["last_publish_utc"] = slot_iso
        _save_schedule_state(spath, state)
    return slot_iso


def _normalize_word(word: str) -> str:
    return re.sub(r"^[^\w\u0900-\u097F]+|[^\w\u0900-\u097F]+$", "", str(word or "")).lower()


def find_beep_spans(words: list[tuple[float, float, str]], *, pad: float = 0.05, bad_words=None) -> list[tuple[float, float]]:
    """Match whole words case-insensitively against BAD_WORDS and merge overlapping spans."""
    vocab = BAD_WORDS if bad_words is None else bad_words
    raw: list[tuple[float, float]] = []
    for start, end, token in words:
        if _normalize_word(token) in vocab and end > start:
            raw.append((max(0.0, float(start) - pad), float(end) + pad))
    if not raw:
        return []
    raw.sort()
    merged = [raw[0]]
    for a, b in raw[1:]:
        if a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def scan_profanity(video: Path, start_s: float, end_s: float, mic_stream: int, *, model=None) -> list[tuple[float, float]]:
    """Extract temp 16 kHz mono WAV for this episode window, run Whisper word timestamps, and delete temp WAV."""
    DEFAULT_TMP_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=DEFAULT_TMP_DIR, prefix="ep-beep-", suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-nostdin",
                "-ss", f"{start_s:.3f}", "-t", f"{end_s - start_s:.3f}",
                "-i", str(video), "-map", f"0:a:{mic_stream}",
                "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path),
            ],
            check=True, timeout=300,
        )
        if model is None:
            import clipsurge.config  # registers nvidia CUDA DLLs
            from faster_whisper import WhisperModel
            model = WhisperModel(
                "small", device="cuda", compute_type="float16", download_root=str(WHISPER_DIR)
            )
        segs, _ = model.transcribe(str(wav_path), language="hi", word_timestamps=True, vad_filter=True)
        words = [
            (float(w.start), float(w.end), w.word)
            for s in segs
            for w in (s.words or [])
            if w.word
        ]
        return find_beep_spans(words)
    finally:
        wav_path.unlink(missing_ok=True)


def build_beep_filtergraph(audio_count: int, beep_spans: list[tuple[float, float]], duration_sec: float) -> str:
    """Build FFmpeg filter_complex mixing all audio tracks, muting bad-word spans, and overlaying 1 kHz -14 dB beeps."""
    parts = []
    if audio_count <= 1:
        parts.append("[0:a:0]aresample=48000,aformat=channel_layouts=stereo[mix]")
    else:
        labels = ""
        for idx in range(audio_count):
            parts.append(f"[0:a:{idx}]aresample=48000,aformat=channel_layouts=stereo[a{idx}]")
            labels += f"[a{idx}]"
        parts.append(f"{labels}amix=inputs={audio_count}:duration=first:normalize=0[mix]")

    if not beep_spans:
        parts.append("[mix]alimiter=limit=0.95:level=0:latency=1[aout]")
        return ";".join(parts)

    enable_expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in beep_spans)
    parts.append(f"[mix]volume=0:enable='{enable_expr}'[muted]")
    parts.append(
        f"sine=frequency=1000:duration={max(0.1, duration_sec):.3f}:sample_rate=48000,"
        f"aformat=channel_layouts=stereo,volume=-14dB,volume=0:enable='not({enable_expr})'[beeps]"
    )
    parts.append("[muted][beeps]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=0:latency=1[aout]")
    return ";".join(parts)


def render_episode(
    source: Path,
    dest: Path,
    start_s: float,
    end_s: float,
    audio_count: int,
    beep_spans: list[tuple[float, float]],
) -> None:
    """Stream-copy video (-c:v copy) and encode mixed/beeped stereo AAC 192k with +faststart."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dur = end_s - start_s
    fc = build_beep_filtergraph(audio_count, beep_spans, dur)
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-nostdin",
        "-ss", f"{start_s:.3f}", "-t", f"{dur:.3f}",
        "-i", str(source),
        "-filter_complex", fc,
        "-map", "0:v:0", "-c:v", "copy",
        "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ac", "2",
        "-movflags", "+faststart",
        str(dest),
    ]
    subprocess.run(cmd, check=True, timeout=1800)


def _format_ist(utc_iso: str) -> str:
    dt = datetime.fromisoformat(utc_iso.replace("Z", "+00:00")).astimezone(IST)
    return dt.strftime("%Y-%m-%d %H:%M IST")


def _print_summary(items: list[dict]) -> None:
    uploaded = sum(1 for it in items if it.get("video_id"))
    print("\nEP | Duration | Beeps | Publish At (IST & UTC) | Video ID / Local Only")
    print("-" * 92)
    for it in items:
        vid_col = it.get("video_id") or "Local Only"
        print(
            f"EP {it['episode']:02d} | {it['duration_min']:5.1f}m | {it['beeps']:5d} | "
            f"{_format_ist(it['publish_at'])} ({it['publish_at']}) | {vid_col}"
        )
    print(f"\nProgress: {uploaded}/{len(items)} episode(s) uploaded.", flush=True)


def upload_pending_manifests(out_dir: Path = DEFAULT_OUT_DIR) -> int:
    """Upload any already-rendered episodes missing video_id across *_schedule.json manifests."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        print("No pending long-form episodes found.", flush=True)
        return 0
    manifests = sorted(out_dir.glob("*_schedule.json"))
    if not manifests:
        print("No pending long-form episodes found.", flush=True)
        return 0
    pending_total = 0
    uploaded_total = 0
    yt = None
    for mpath in manifests:
        try:
            items = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(items, list):
            continue
        todo = [it for it in items if not it.get("video_id") and Path(it.get("file", "")).is_file()]
        if not todo:
            continue
        pending_total += len(todo)
        if yt is None:
            import youtube_upload
            if not youtube_upload.ready():
                print("YouTube is not connected; skipping pending long-form episode uploads.", file=sys.stderr, flush=True)
                return 0
            yt = youtube_upload
        for item in todo:
            title = item.get("title") or Path(item["file"]).stem
            game = title.split(" Gameplay Episode ")[0].strip() if " Gameplay Episode " in title else "Gameplay"
            tag = "".join(ch for ch in game.title() if ch.isalnum())
            desc = f"{game} Hindi gameplay — Episode {item['episode']}.\n\n#{tag} #HindiGaming #Gameplay"
            print(
                f"Uploading long-form episode: {title} (scheduled {_format_ist(item['publish_at'])})",
                flush=True,
            )
            vid_id = yt.upload_full_video(
                Path(item["file"]),
                game,
                privacy="private",
                playlist_name=game,
                title=title,
                description=desc,
                publish_at=item["publish_at"],
            )
            item["video_id"] = vid_id
            uploaded_total += 1
            mpath.write_text(json.dumps(items, indent=2), encoding="utf-8")
            print(f"Uploaded EP {item['episode']:02d} -> https://youtu.be/{vid_id} ({uploaded_total}/{pending_total})", flush=True)
    if pending_total == 0:
        print("No pending long-form episodes to upload.", flush=True)
    else:
        print(f"Long-form episodes uploaded: {uploaded_total}/{pending_total}.", flush=True)
    return uploaded_total


def run(
    video: Path,
    *,
    game: str,
    start_ep: int | None = None,
    minutes: int = 35,
    gap_days: int = 3,
    mic_stream: int = 1,
    out_dir: Path = DEFAULT_OUT_DIR,
    no_beep: bool = False,
    upload: bool = False,
    schedule_file: Path = DEFAULT_SCHEDULE_FILE,
    whisper_model=None,
) -> list[dict]:
    video = Path(video)
    if not video.is_file():
        raise FileNotFoundError(video)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / f"{video.stem}_schedule.json"

    total_dur, audio_count = _probe(video)
    if audio_count < 1:
        raise ValueError(f"No audio streams found in {video}")
    safe_mic = max(0, min(int(mic_stream), audio_count - 1))

    state = _load_schedule_state(schedule_file)
    if start_ep is None:
        ep_num = int(state.get("last_episode_by_game", {}).get(game, 0)) + 1
    else:
        ep_num = int(start_ep)

    existing_by_ep = {}
    if manifest_path.is_file():
        try:
            for row in json.loads(manifest_path.read_text(encoding="utf-8")):
                existing_by_ep[int(row["episode"])] = row
        except (OSError, ValueError, KeyError):
            pass

    ranges = episode_ranges(total_dur, target_minutes=minutes, min_tail_minutes=10)
    total_eps = len(ranges)
    print(
        f"Splitting {video.name} ({total_dur/60:.1f}m) into {total_eps} episode(s) (~{minutes}m each)...",
        flush=True,
    )
    manifest: list[dict] = []

    for offset, (s0, e0) in enumerate(ranges):
        cur_ep = ep_num + offset
        prev = existing_by_ep.get(cur_ep, {})
        ep_file = out_dir / f"{re.sub(r'[^A-Za-z0-9]+', '-', game).strip('-')}-Ep-{cur_ep:02d}.mp4"
        title = f"{game} Gameplay Episode {cur_ep} (Hindi)"

        if prev.get("file") and Path(prev["file"]).is_file():
            ep_file = Path(prev["file"])
            beep_count = int(prev.get("beeps", 0))
            print(f"[EP {offset + 1}/{total_eps}] Reusing existing {ep_file.name} ({ep_file.stat().st_size/1024**3:.2f} GB)", flush=True)
        else:
            if no_beep:
                spans = []
            else:
                print(f"[EP {offset + 1}/{total_eps}] Scanning profanity with Whisper ({(e0 - s0)/60:.1f}m)...", flush=True)
                spans = scan_profanity(video, s0, e0, safe_mic, model=whisper_model)
            print(f"[EP {offset + 1}/{total_eps}] Found {len(spans)} beep span(s); rendering {ep_file.name} (-c:v copy)...", flush=True)
            render_episode(video, ep_file, s0, e0, audio_count, spans)
            beep_count = len(spans)
            print(f"[EP {offset + 1}/{total_eps}] Rendered {ep_file.name} ({ep_file.stat().st_size/1024**3:.2f} GB)", flush=True)

        publish_at = prev.get("publish_at") or next_publish_slot(schedule_file, gap_days=gap_days)
        video_id = prev.get("video_id")

        item = {
            "episode": cur_ep,
            "title": title,
            "file": str(ep_file),
            "duration_min": round((e0 - s0) / 60.0, 2),
            "beeps": beep_count,
            "publish_at": publish_at,
            "video_id": video_id,
        }
        manifest.append(item)
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Update per-game last episode number in continuing tracker.
    state = _load_schedule_state(schedule_file)
    state.setdefault("last_episode_by_game", {})[game] = ep_num + len(ranges) - 1
    _save_schedule_state(schedule_file, state)

    if upload:
        import youtube_upload
        if not youtube_upload.ready():
            raise RuntimeError("YouTube is not connected. Run Connect-YouTube.bat first.")
        done_count = sum(1 for it in manifest if it.get("video_id"))
        for idx_m, item in enumerate(manifest, 1):
            if item.get("video_id"):
                print(f"[EP {idx_m}/{len(manifest)}] Skipping EP {item['episode']:02d} (already uploaded: {item['video_id']})", flush=True)
                continue
            tag = "".join(ch for ch in game.title() if ch.isalnum())
            desc = (
                f"{game} Hindi gameplay — Episode {item['episode']}.\n\n"
                f"#{tag} #HindiGaming #Gameplay"
            )
            print(
                f"[EP {idx_m}/{len(manifest)}] Uploading {item['title']} (scheduled {_format_ist(item['publish_at'])})...",
                flush=True,
            )
            vid_id = youtube_upload.upload_full_video(
                Path(item["file"]),
                game,
                privacy="private",
                playlist_name=game,
                title=item["title"],
                description=desc,
                publish_at=item["publish_at"],
            )
            item["video_id"] = vid_id
            done_count += 1
            manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            print(
                f"[EP {idx_m}/{len(manifest)}] Uploaded -> https://youtu.be/{vid_id} ({done_count}/{len(manifest)} uploaded)",
                flush=True,
            )

    _print_summary(manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, nargs="?", help="Path to raw long-form .mp4 recording")
    parser.add_argument("--game", help='Game title, e.g. "Far Cry 5"')
    parser.add_argument("--start-ep", type=int, default=None, help="Starting episode number (auto-continues if omitted)")
    parser.add_argument("--minutes", type=int, default=35, help="Target episode length in minutes")
    parser.add_argument("--gap-days", type=int, default=3, help="Rolling gap in days between scheduled uploads")
    parser.add_argument("--mic-stream", type=int, default=1, help="Audio stream index for mic profanity scan (clamped safely)")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--no-beep", action="store_true", help="Skip Whisper profanity scan and beeping")
    parser.add_argument("--upload", action="store_true", help="Upload & schedule episodes via YouTube API")
    parser.add_argument("--auto-upload-pending", action="store_true",
                        help="Upload any pending episodes across *_schedule.json manifests (used by Run-Nightly.ps1)")
    args = parser.parse_args()

    if args.auto_upload_pending:
        upload_pending_manifests(args.out_dir)
        return 0
    if not args.video or not args.game:
        parser.error("video and --game are required unless --auto-upload-pending is used")

    run(
        args.video,
        game=args.game,
        start_ep=args.start_ep,
        minutes=args.minutes,
        gap_days=args.gap_days,
        mic_stream=args.mic_stream,
        out_dir=args.out_dir,
        no_beep=args.no_beep,
        upload=args.upload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
