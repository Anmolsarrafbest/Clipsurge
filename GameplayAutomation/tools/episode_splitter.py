"""Nightly long-form edits and scheduled uploads. Manual renders stay local by default."""
from __future__ import annotations

import argparse
import os
import time
import shutil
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

import run_gameplay as app
import long_form_slots as slots
import channel_uploads
import storage_cleanup
import longform_matches
import longform_condenser
import candidate_state
from publication_gate import cutoff_datetime_ist, can_finish_before_cutoff, is_quota_exceeded_error
from clipsurge import env_config
from episode_edit import natural_ranges, event_title, valid_title

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_OUT_DIR = ROOT / "exports" / "longform_episodes"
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


def scan_profanity_wav(wav_path: Path | str, *, model=None) -> list[tuple[float, float]]:
    """Run Whisper word timestamps on an already-extracted 16 kHz mono WAV and return beep spans."""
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
        return scan_profanity_wav(wav_path, model=model)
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
    *,
    gameplay_segs: list[tuple[float, float]] | None = None,
    match_titles: list[str] | None = None,
) -> float:
    """Decode through the cut for frame-accurate starts, removing loading waits with xfade + title cards."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dur = end_s - start_s
    if gameplay_segs and len(gameplay_segs) >= 2:
        fc, expected_dur = longform_matches.build_match_transition_filtergraph(
            gameplay_segs, start_s, audio_count, beep_spans, match_titles=match_titles,
        )
        v_map = "[vout]"
    else:
        fc = build_beep_filtergraph(audio_count, beep_spans, dur)
        expected_dur = dur
        v_map = "0:v:0"
    cmd = [
        "ffmpeg", "-v", "error", "-n", "-nostdin", "-xerror",
        "-ss", f"{start_s:.3f}", "-t", f"{dur:.3f}",
        "-i", str(source),
        "-filter_complex", fc,
        "-map", v_map, "-t", f"{expected_dur:.3f}", "-c:v", "h264_nvenc", "-preset", "p5",
        "-pix_fmt", "yuv420p", "-rc", "vbr", "-b:v", "10M", "-maxrate", "12M", "-bufsize", "24M",
        "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ac", "2",
        "-movflags", "+faststart",
        str(dest),
    ]
    subprocess.run(cmd, check=True, timeout=7200)
    return expected_dur



STATE = ROOT / "GameplayAutomation" / "state"
RECORDINGS = Path(r"E:\Gaming Videos")
EXPORTS = ROOT / "exports"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        tmp = Path(f.name)
        json.dump(items, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def identity(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def require_space(seconds, root):
    # 12 Mbps capped video, AAC, container, Whisper scratch and a free-space reserve.
    while not root.exists():
        root = root.parent
    free = shutil.disk_usage(root).free
    required = int(seconds * 1_600_000) + 1024**3
    if free < required:
        raise OSError(f"Waiting for space on {root.anchor} "
                      f"({free/1024**3:.2f} GiB free, need {required/1024**3:.2f} GiB)")


def verify(path, expected):
    if path.resolve() != path.absolute() or path.stat().st_nlink != 1:
        raise ValueError("Unsafe edit path")
    before = identity(path)
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)], timeout=30))
    streams = info["streams"]
    if (sorted(s["codec_type"] for s in streams) != ["audio", "video"]
            or any(not abs(float(s["duration"]) - expected) <= .3 for s in streams)):
        raise ValueError(f"Incomplete audio or video in {path.name}")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode",
                    "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                   check=True, timeout=7200)
    digest = app.reel_digest(path)
    if before != identity(path):
        raise ValueError("Edit changed during verification")
    return digest


def matches(row):
    path = Path(row["file"])
    return (path.is_file() and path.absolute() == path.resolve() and path.stat().st_nlink == 1
            and row.get("sha256") and app.reel_digest(path) == row["sha256"])


def manifest_for(video, fp, out):
    return out / f"{app.basename(video.stem)}-{fp.split(':')[-1]}_schedule.json"


def produce(video, game, out, config, *, mic_stream=1, minutes=50, no_beep=False, whisper_model=None):
    """Persist the complete cut plan first. Resume only files that were fully decoded."""
    video = video.absolute()
    original = identity(video)
    fp = app.file_fingerprint(video)
    total, audio = _probe(video)
    if audio < 1 or total <= 180:
        raise ValueError("Expected a long-form recording with audio")
    mic = min(max(mic_stream, 0), audio - 1)
    manifest = manifest_for(video, fp, out)
    if manifest.exists():
        rows = load_json(manifest)
        if not rows or any(r["source_id"] != original or r["source"] != str(video)
                           or r["fp"] != fp or r["game"] != game for r in rows):
            raise ValueError("Source does not match saved plan")
    else:
        require_space(total, out)
        ranges = natural_ranges(video, total, mic, minutes)
        folder = (EXPORTS / app.basename(game) / "Long Videos" / slots.today().isoformat()
                  if out == DEFAULT_OUT_DIR else out)
        rows = [dict(source=str(video), source_id=original, fp=fp, game=game, start=a, end=b,
                     episode=i, duration_min=round((b-a)/60, 2), video_id=None,
                     file=str(folder / f"{app.basename(game)}-{fp.split(':')[-1]}-{i:02d}.mp4"))
                for i, (a, b) in enumerate(ranges, 1)]
        save(manifest, rows)

    for row in rows:
        if row.get("sha256"):
            if not matches(row):
                raise ValueError("Verified edit missing or changed. Keeping the original.")
            continue
        if identity(video) != original:
            raise ValueError("Recording changed")
        require_space(sum(r["end"] - r["start"] for r in rows if not r.get("sha256")), out)
        dest = Path(row["file"])
        if dest.exists() or dest.resolve() != dest.absolute() or dest.drive != ROOT.drive:
            raise ValueError(f"Refusing to overwrite or redirect {dest}")
        a, b = row["start"], row["end"]
        print(f"Editing {video.name} from {a/60:.2f} to {b/60:.2f} min")
        spans = [] if no_beep else scan_profanity(video, a, b, mic, model=whisper_model)
        loading_spans = []
        match_segs = [(a, b)]
        if config.get("cut_loading_screens", True):
            if app.is_delta(game):
                try:
                    import delta_long_form
                    full_dur, _ = _probe(video)
                    gp_spans = delta_long_form.scan_gameplay(video, full_dur)
                    clipped = [(max(a, s0), min(b, e0)) for s0, e0 in gp_spans if min(b, e0) > max(a, s0)]
                    if len(clipped) >= 2:
                        match_segs = clipped
                        loading_spans = [
                            (clipped[i][1], clipped[i + 1][0])
                            for i in range(len(clipped) - 1)
                            if clipped[i + 1][0] > clipped[i][1]
                        ]
                except Exception as exc:
                    print(f"[matches] Delta Force OCR scan unavailable ({type(exc).__name__}); using fast visual scan.")
                    loading_spans = longform_matches.detect_loading_spans(video, a, b)
                    match_segs = longform_matches.gameplay_segments(a, b, loading_spans)
            else:
                loading_spans = longform_matches.detect_loading_spans(video, a, b)
                match_segs = longform_matches.gameplay_segments(a, b, loading_spans)
            if len(match_segs) >= 2:
                saved_s = sum(y - x for x, y in loading_spans)
                print(
                    f"[matches] Cutting {len(loading_spans)} loading/waiting gap(s) "
                    f"(saved {saved_s:.1f}s) with {len(match_segs) - 1} xfade transition(s) & title card(s)."
                )
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            part = Path(tmp) / "partial.mp4"
            expected_dur = render_episode(
                video, part, a, b, audio, spans,
                gameplay_segs=match_segs if len(match_segs) >= 2 else None,
            )
            digest = verify(part, expected_dur)
            if identity(video) != original:
                raise ValueError("Recording changed during render")
            part.rename(dest)
        row.update(
            sha256=digest, beeps=len(spans), scanned=not no_beep,
            loading_cuts=len(loading_spans), matches_count=len(match_segs),
            duration_min=round(expected_dur / 60.0, 2),
        )
        save(manifest, rows)
    title_edits(manifest, rows, config)
    return manifest, rows


def produce_condensed(
    video,
    game,
    out,
    config,
    state=None,
    *,
    state_file=None,
    mic_stream=1,
    no_beep=False,
    whisper_model=None,
    dry_run=False,
    signals=None,
    word_bounds=None,
    candidate_data=None,
):
    """Phase 2: Condense dead air/menus, gate watchability (PUBLISH vs HOLD), and split scene-break episodes."""
    video = Path(video).absolute()
    original = identity(video)
    fp = app.file_fingerprint(video)
    total, audio = _probe(video)
    if audio < 1 or total <= 180:
        raise ValueError("Expected a long-form recording with audio")
    mic = min(max(mic_stream, 0), audio - 1)
    manifest = manifest_for(video, fp, out)

    if manifest.exists() and not dry_run:
        rows = load_json(manifest)
        if not rows or any(r["source_id"] != original or r["source"] != str(video)
                           or r["fp"] != fp or r["game"] != game for r in rows):
            raise ValueError("Source does not match saved plan")
    else:
        sig = signals if signals is not None else longform_condenser.extract_recording_signals(
            video, game=game, has_mic=(audio >= 2),
        )
        story = bool(sig.get("story_game", longform_condenser.is_story_game(game)))
        segs = longform_condenser.keep_segments(
            sig["action"],
            sig["mic_speech"],
            sig.get("excited"),
            sig.get("story_speech"),
            sig.get("dead"),
            story_game=story,
            word_bounds=word_bounds,
            total_duration=total,
        )
        inventory = [dict(c) for c in sig.get("candidates") or []]
        if candidate_data is None:
            state_root = Path(state_file).parent if state_file else STATE
            directory = candidate_state.directory_for(state_root, video)
            candidate_data = candidate_state.read_saved(directory, video)
            if (not dry_run and signals is None and not story and audio == 1 and inventory
                    and env_config.head_shorts_editor_llm(False)):
                candidate_data = candidate_state.run(video, game, directory, intake=None, use_llm=True,
                                                     evaluate=None, deadline=time.time() + 45*60)
        if candidate_data:
            if (candidate_data.get("source_key") != candidate_state.source_key(video)
                    or (candidate_data.get("offline") and not dry_run)):
                raise ValueError("Invalid candidate inventory for long-form production")
            scores = {c["peak_sec"]: c["triage_score"] for c in candidate_data["candidates"]
                      if type(c.get("triage_score")) is int and 0 <= c["triage_score"] <= 10}
            for c in inventory:
                c["triage_score"] = scores.get(c["peak_sec"])
        verdict = longform_condenser.evaluate_watchability(
            segs, total, inventory, story_game=story, require_triage=True,
        )
        print(f"[longform] {verdict['hot_moments']} triaged highlights, "
              f"{verdict['missing_triage']} unscored peaks.", flush=True)
        if verdict["decision"] == "DEFER":
            print(f"[longform] DEFER {video.name}: {verdict['reason']}", flush=True)
            return None, []
        # Check if user manually promoted a previously held recording via --promote-held.
        rec_key = str(video.resolve()).casefold()
        existing_row = None
        if isinstance(state, dict):
            existing_row = state.get(rec_key)
            if existing_row is None:
                existing_row = next(
                    (r for k, r in state.items() if k != "_meta" and isinstance(r, dict) and r.get("fingerprint") == fp),
                    None,
                )
        promoted = bool(existing_row and existing_row.get("promoted_at") and str(existing_row.get("longform_status", "")).upper() == "PUBLISH")
        if verdict["decision"] == "HOLD" and not promoted:
            print(longform_condenser.format_hold_log(video.name, verdict), flush=True)
            if not dry_run and isinstance(state, dict):
                row = existing_row if existing_row is not None else state.setdefault(rec_key, {
                    "source_path": str(video),
                    "fingerprint": fp,
                    "game": game,
                    "version": [original[2], original[3]],
                })
                row["longform_status"] = "HOLD"
                row["held_since"] = row.get("held_since") or longform_condenser.utc_now_iso()
                row["longform_watchability"] = verdict
                if state_file is not None:
                    app.save_state(state_file, state)
            if dry_run:
                print(longform_condenser.format_dry_run_report(video.name, verdict, []), flush=True)
            return None, []

        if promoted and verdict["decision"] == "HOLD":
            print(f"[longform] PROMOTED {video.name} (overriding HOLD -> PUBLISH).", flush=True)
            if not segs:
                segs = [(0.0, float(total))]
        episodes = longform_condenser.split_episodes(
            segs,
            energy=sig.get("energy"),
            speech=sig.get("mic_speech"),
            word_bounds=word_bounds,
        )
        if dry_run:
            print(longform_condenser.format_dry_run_report(video.name, verdict, episodes), flush=True)
            return None, episodes

        require_space(sum(b - a for ep in episodes for a, b in ep), out)
        folder = (EXPORTS / app.basename(game) / "Long Videos" / slots.today().isoformat()
                  if out == DEFAULT_OUT_DIR else out)
        rows = [
            dict(
                source=str(video), source_id=original, fp=fp, game=game,
                condensed=True, segments=ep,
                start=ep[0][0], end=ep[-1][1],
                episode=i, duration_min=round(sum(b - a for a, b in ep) / 60.0, 2),
                video_id=None, watchability=verdict,
                file=str(folder / f"{app.basename(game)}-{fp.split(':')[-1]}-{i:02d}.mp4"),
            )
            for i, ep in enumerate(episodes, 1)
        ]
        save(manifest, rows)
        if isinstance(state, dict):
            row = existing_row if existing_row is not None else state.setdefault(rec_key, {
                "source_path": str(video),
                "fingerprint": fp,
                "game": game,
                "version": [original[2], original[3]],
            })
            row["longform_status"] = "PUBLISH"
            row.pop("held_since", None)
            row["longform_watchability"] = verdict
            if state_file is not None:
                app.save_state(state_file, state)

    for row in rows:
        if row.get("sha256"):
            if not matches(row):
                raise ValueError("Verified edit missing or changed. Keeping the original.")
            continue
        if identity(video) != original:
            raise ValueError("Recording changed")
        ep_segs = [tuple(p) for p in row["segments"]]
        ep_dur = sum(b - a for a, b in ep_segs)
        require_space(ep_dur, out)
        dest = Path(row["file"])
        if dest.exists() or dest.resolve() != dest.absolute() or dest.drive != ROOT.drive:
            raise ValueError(f"Refusing to overwrite or redirect {dest}")
        scanner = None if no_beep else (lambda wav: scan_profanity_wav(wav, model=whisper_model))
        res = longform_condenser.render_condensed_episode(
            video, ep_segs, dest,
            audio_count=audio,
            profanity_scanner=scanner,
            verifier=verify,
        )
        if identity(video) != original:
            raise ValueError("Recording changed during render")
        row.update(
            sha256=res["sha256"], beeps=int(res.get("beeps", 0)), scanned=not no_beep,
            duration_min=round(res["duration_sec"] / 60.0, 2),
            encoder=res["encoder"], mic_gain_db=res["mic_gain_db"],
            two_pass_loudnorm=bool(res.get("two_pass_loudnorm", False)),
            final_loudness=res.get("final_loudness"),
        )
        save(manifest, rows)
    title_edits(manifest, rows, config)
    return manifest, rows


def title_edits(manifest, rows, config):
    for row in rows:
        if row.get("video_id") or valid_title(row.get("title")):
            continue
        path = Path(row["file"])
        game = row.get("game") or row["title"].split(" Gameplay Episode ")[0]
        duration = _probe(path)[0]
        previous = [r["title"] for r in rows if r.get("title")]
        title = event_title(path, game, duration, DEFAULT_TMP_DIR, config, previous)
        row.update(title=title, game=game)
        save(manifest, rows)


def allowed(video, fp, game, config, state):
    paths, blocked, _, excluded = app.upload_exclusions(state, config)
    if (str(video.resolve()).casefold() in paths or fp in blocked
            or app.shorts_only(config, video, fp)):
        return False
    for key, row in state.items():
        if key != "_meta" and row.get("fingerprint") == fp and not row.get("recording_key"):
            # A Shorts-only Delta ledger marker suppresses raw uploads, not new verified edits.
            skip_raw = (row.get("daily_delta_short") and row.get("full_upload_attempt") == "skip")
            if (excluded(key, row) or row.get("full_youtube_id")
                    or (row.get("full_upload_attempt") and not skip_raw)):
                return False
    # A Way Out has scenes which require an explicit visual review of the full source.
    if channel_uploads.normalized(game) == "a way out" and fp not in config.get("reviewed_long_form", []):
        print(f"Waiting for visual review of {video.name}")
        return False
    return True


def retire(video, manifest, config, state, videos, *, preview=None, protected=()):
    """Only nightly discovery supplies a source path. Never unlink a path taken from JSON."""
    if config.get("delete_verified_split_sources") is not True:
        return False
    rows = load_json(manifest)
    if not rows or not all(r.get("sha256") and r.get("scanned") and valid_title(r.get("title")) for r in rows):
        return False
    if video in protected or storage_cleanup.pending_reference(state, video):
        return False
    if (not video.is_relative_to(RECORDINGS) or video.resolve() != video or video.stat().st_nlink != 1
            or video.suffix.lower() not in app.VIDEO_TYPES or len(video.relative_to(RECORDINGS).parts) < 2):
        return False
    game = video.relative_to(RECORDINGS).parts[0]
    fp = app.file_fingerprint(video)
    before = identity(video)
    if not allowed(video, fp, game, config, state):
        return False
    for key, row in state.items():
        parent = state.get(row.get("recording_key") or key, {})
        if (parent.get("fingerprint") == fp and row.get("reel")
                and not app.delta_footage.rendered(app, row)):
            print(f"Keeping {video.name} until its Shorts are rendered")
            return False
    archive = None
    if app.is_delta(game) and config.get("delta_saved_footage"):
        archive = state["_meta"]["delta_footage"].get(fp)
        needed = app.delta_footage.pending_edits(app, state, STATE, False)
        if (not archive or needed is None or fp in needed or archive.get("verify_hold")
                or not archive.get("count") or archive.get("verified_manifest") != archive["manifest_hash"]
                or Path(archive["source"]) != video or archive["version"] != app.delta_footage.stamp(video)):
            return False
        if not archive.get("released"):
            app.delta_footage.open_archive(EXPORTS/"Delta-Force"/"Saved Footage", archive)

    duration, audio_count = _probe(video)
    is_condensed = all(r.get("condensed") for r in rows)
    cursor = 0
    checked = {}
    for i, r in enumerate(rows, 1):
        dest = Path(r["file"])
        bad_span = (not r.get("segments")) if is_condensed else (r["start"] != cursor or r["end"] <= cursor)
        if (r["source"] != str(video) or r["fp"] != fp or r["game"] != game or r["source_id"] != before
                or bad_span or r["episode"] != i
                or not dest.is_relative_to(EXPORTS/app.basename(game)/"Long Videos")
                or dest.name != f"{app.basename(game)}-{fp.split(':')[-1]}-{i:02d}.mp4"
                or dest in checked or not matches(r)):
            raise ValueError("Split integrity check failed. Holding original.")
        checked[dest] = identity(dest)
        if not is_condensed:
            cursor = r["end"]
    if ((not is_condensed and cursor != duration) or load_json(manifest) != rows
            or any(identity(p) != v for p, v in checked.items())
            or video.resolve() != video or identity(video) != before or app.file_fingerprint(video) != fp):
        raise ValueError("Coverage or source changed. Holding original.")
    # Verify all uploads even for legacy multi-part manifests, then check the live
    # candidate file immediately before retirement. A missing co-op inventory is pending.
    if not all(r.get("video_id") and storage_cleanup.is_youtube_video_safe_to_clean(
            videos.get(r["video_id"]), env_config.auto_cleanup_allow_scheduled())[0] for r in rows):
        return False
    pending, outstanding = storage_cleanup._source_pending_counts(state, video, fp, state_dir=STATE)
    parent = next((r for k, r in state.items() if k != "_meta" and r.get("fingerprint") == fp
                   and not r.get("recording_key")), {})
    if (is_condensed and parent.get("longform_status") != "PUBLISH") or parent.get("longform_status") == "HOLD":
        return False
    if ((audio_count >= 2 or app.content_modes.mode_for(game) == app.content_modes.COOP)
            and not candidate_state.read_saved(candidate_state.directory_for(STATE, video), video)):
        return False
    if not storage_cleanup.can_delete_raw(parent, pending_candidates=pending,
            unrendered_shorts=outstanding, episodes_verified=True)[0]:
        return False
    if preview is not None:
        preview(video)
        return True
    if archive:
        archive["removing"] = "verified-edit"
        app.save_state(STATE / app.LEDGER_FILENAME, state)
    if (video.resolve() != video or identity(video) != before
            or any(identity(p) != v for p, v in checked.items())):
        raise ValueError("Source changed before removal")
    video.unlink()
    if archive:
        archive["removed"] = archive.pop("removing")
        app.save_state(STATE / app.LEDGER_FILENAME, state)
    print(f"Removed verified recording {video.name}, {len(rows)} edits retained")
    return True


def next_release(videos, rows, now, *, gap_days: int | None = None, state: dict | None = None):
    """Anchor strictly to max(latest channel release, latest local ledger date) + gap_days at 7 PM IST."""
    gap = max(1, int(gap_days if gap_days is not None else env_config.longform_schedule_gap_days(3)))
    local_now = now.astimezone(IST)
    first = local_now.replace(hour=19, minute=0, second=0, microsecond=0)
    if first <= local_now + timedelta(minutes=30):
        first += timedelta(days=1)

    anchors = []
    for day, _title in slots.releases(videos):
        anchors.append(day)
    for res_str in slots.reserved(STATE):
        try:
            anchors.append(datetime.fromisoformat(res_str).date())
        except ValueError:
            pass
    for row in rows or ():
        if row.get("video_id") and row.get("publish_at"):
            try:
                anchors.append(datetime.fromisoformat(str(row["publish_at"]).replace("Z", "+00:00")).astimezone(IST).date())
            except ValueError:
                pass
    if isinstance(state, dict):
        last_raw = (state.get("_meta") or {}).get("last_longform_publish_utc")
        if last_raw:
            try:
                anchors.append(datetime.fromisoformat(str(last_raw).replace("Z", "+00:00")).astimezone(IST).date())
            except ValueError:
                pass

    if anchors:
        target_day = max(anchors) + timedelta(days=gap)
        if target_day < first.date():
            target_day = first.date()
    else:
        target_day = first.date()

    candidate = local_now.replace(
        year=target_day.year, month=target_day.month, day=target_day.day,
        hour=19, minute=0, second=0, microsecond=0,
    )
    return candidate.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def upload_one(manifest, rows, config, state, videos, *, now_ist=None, cutoff_ist=None, measured_mbps=None):
    import youtube_upload
    if state.get("_meta", {}).get("youtube_hold"):
        print("Long-form upload deferred by the existing YouTube hold.")
        return False
    pending = [r for r in rows if not r.get("video_id")]
    if not pending:
        return False
    if any(r.get("source") and not r.get("sha256") for r in rows):
        return False  # An interrupted batch needs the source to resume.
    row = pending[0]
    path = Path(row["file"])
    if path.resolve() != path.absolute() or not path.is_file() or path.suffix.lower() != ".mp4":
        raise ValueError("Missing or redirected long-form edit")
    if row.get("source"):
        if (manifest.parent == DEFAULT_OUT_DIR and
                not path.is_relative_to(EXPORTS/app.basename(row["game"])/"Long Videos")):
            raise ValueError("Unexpected automatic edit location")
        if not allowed(Path(row["source"]), row["fp"], row["game"], config, state):
            return False
        if not row.get("scanned") or not matches(row) or app.file_fingerprint(path) == row["fp"]:
            raise ValueError("Edit is unverified, raw or changed")
    else:
        # Legacy flat schedules have no original fingerprint. Require a local sibling edit.
        if path.parent.resolve() != manifest.parent.resolve():
            raise ValueError("Legacy edit outside its manifest folder")
        game = row.get("game") or row["title"].split(" Gameplay Episode ")[0]
        original = RECORDINGS / game / (manifest.name.removesuffix("_schedule.json") + ".mp4")
        if not allowed(original, app.file_fingerprint(original) if original.is_file() else "", game, config, state):
            return False
        verify(path, row["duration_min"] * 60)
    title_edits(manifest, rows, config)
    game = row.get("game") or row["title"].split(" Gameplay Episode ")[0]
    match = channel_uploads.match(videos, path, row["title"], app.media_info)
    if match and match[2]:
        row.update(video_id=match[0], uploading=False)
        save(manifest, rows)
        print(f"Already on channel: {row['title']}")
        return False
    if match or row.get("uploading"):
        print(f"Uncertain upload, holding for reconciliation: {path.name}")
        return False
    ref_now = (now_ist or datetime.now(IST)).astimezone(IST)
    if cutoff_ist is not None:
        fits, est_sec, _eff = can_finish_before_cutoff(path, ref_now, cutoff_ist, measured_mbps=measured_mbps)
        if not fits:
            size_gb = path.stat().st_size / 1e9
            print(
                f"[upload] Deferring {path.name} ({size_gb:.2f} GB, est. {est_sec/60:.1f} min) "
                f"— would exceed {cutoff_ist.strftime('%H:%M')} IST cutoff; leaving queued for tomorrow."
            )
            return None
    at = next_release(videos, rows, ref_now, state=state)
    previous = state.get("_meta", {}).get("full_uploads_by_date", {}).get(slots.today().isoformat(), 0)
    if not slots.claim(STATE, path, videos, at, previous_uploads=previous):
        print(f"Long-form release slot {at} already taken. Keeping edit queued.")
        return False
    row.update(uploading=True, publish_at=at)
    save(manifest, rows)

    def accepted(video_id):
        if not video_id:
            raise ValueError("Missing YouTube ID")
        row.update(video_id=video_id, uploading=False, uploaded_at=datetime.now(timezone.utc).isoformat())
        save(manifest, rows)
        if isinstance(state, dict):
            meta = state.setdefault("_meta", {})
            prev_last = meta.get("last_longform_publish_utc")
            if not prev_last or at > prev_last:
                meta["last_longform_publish_utc"] = at
            try:
                app.save_state(STATE / app.LEDGER_FILENAME, state)
            except Exception:
                pass

    tag = "".join(ch for ch in game.title() if ch.isalnum())
    print(f"Scheduling {row['title']} for {at} UTC")
    t0 = time.monotonic()
    try:
        result = youtube_upload.upload_full_video(
            path, game, privacy="private", playlist_name=game, title=row["title"],
            description=f"{row['title']}\n\n#{tag} #HindiGaming", publish_at=at,
            on_uploaded=accepted, work_dir=path.parent)
    except Exception as exc:
        if is_quota_exceeded_error(exc):
            row.pop("uploading", None)
            row.pop("publish_at", None)
            save(manifest, rows)
            print("[upload] YouTube quotaExceeded; stopping remaining uploads cleanly for tomorrow.")
            raise
        raise
    elapsed = max(0.1, time.monotonic() - t0)
    if not row.get("video_id"):
        accepted(result)
    if isinstance(videos, dict) and row.get("video_id"):
        videos[row["video_id"]] = {
            "snippet": {"title": row["title"], "publishedAt": at},
            "status": {"privacyStatus": "private", "publishAt": at},
            "contentDetails": {"duration": f"PT{max(181, int(row.get('duration_min', 30) * 60))}S"},
        }
    return {"bytes": path.stat().st_size, "elapsed": elapsed, "publish_at": at, "video_id": row["video_id"]}


def discover(root, config, state):
    ignore = app.IGNORE_FOLDERS | {name.casefold() for name in config.get(
        "long_form_folders", ["Long Form", "Top 10", "Compilations"])}
    seen = set()
    for video in sorted((p for p in root.rglob("*") if p.suffix.lower() in app.VIDEO_TYPES and p.is_file()),
                        key=lambda p: p.stat().st_mtime_ns):
        rel = video.relative_to(root)
        if (len(rel.parts) < 2 or rel.parts[0].casefold() in ignore or video != video.resolve()
                or time.time() - video.stat().st_mtime < app.MIN_AGE_SECONDS):
            continue
        game = rel.parts[0]
        fp = app.file_fingerprint(video)
        if fp in seen or not allowed(video, fp, game, config, state):
            continue
        seen.add(fp)
        yield video, game, fp


def nightly(config, state, out, *, plan_only=False, pending_only=False, defer_cleanup=False, render_only=False):
    if config.get("split_long_form") is not True or config.get("upload_edited_highlights") is not True:
        print("Long-form edits disabled.")
        return 0
    manifests = {p: load_json(p) for p in out.glob("*_schedule.json")}
    known = {r["fp"]: p for p, rows in manifests.items() for r in rows if r.get("fp")}
    pending = [p for p, rows in manifests.items() if any(not r.get("video_id") for r in rows)
               and all(not r.get("source") or r.get("sha256") for r in rows)]
    print(f"{len(pending)} pending long-form schedules.")
    videos = None

    def channel():
        nonlocal videos
        if videos is None:
            videos = app.read_channel_uploads()
        return videos

    errors = 0
    uploaded_count = 0
    measured_mbps = None
    quota_hit = render_only or app.publication_gate.quota_held()
    cutoff_ist = cutoff_datetime_ist(datetime.now(IST))
    if not plan_only:
        for manifest in sorted(pending, key=lambda p: p.stat().st_ctime_ns):
            if quota_hit:
                break
            rows = manifests[manifest]
            while any(not r.get("video_id") for r in rows):
                now_ist = datetime.now(IST)
                try:
                    res = upload_one(
                        manifest, rows, config, state, channel(),
                        cutoff_ist=cutoff_ist, measured_mbps=measured_mbps,
                    )
                except Exception as exc:
                    if is_quota_exceeded_error(exc):
                        app.publication_gate.hold_quota()
                        quota_hit = True
                        break
                    print(f"Pending upload held for {manifest.name}: {type(exc).__name__}: {exc}")
                    errors = 1
                    break
                if res is None:
                    # Deferred because it would exceed cutoff.
                    if uploaded_count == 0 and now_ist.hour < 19:
                        print(f"[upload] WARNING: First queued video in {manifest.name} alone exceeds the remaining window before {cutoff_ist.strftime('%H:%M')} IST — check whether episode_splitter should split it smaller.")
                    quota_hit = True  # stop outer loop cleanly for cutoff
                    break
                if not res:
                    break
                uploaded_count += 1
                if isinstance(res, dict) and res.get("elapsed", 0) > 0:
                    measured_mbps = (res["bytes"] * 8.0) / (res["elapsed"] * 1_000_000.0)
                    print(f"[upload] Measured throughput: {measured_mbps:.2f} Mbps ({uploaded_count} uploaded this run)")
    if pending_only:
        return errors

    candidates = []
    for video, game, fp in discover(RECORDINGS, config, state):
        try:
            manifest = known.get(fp, manifest_for(video, fp, out))
            if out / f"{video.stem}_schedule.json" in manifests:
                print(f"Existing legacy schedule for {video.name}")
                continue
            rows = manifests.get(manifest, [])
            if rows and all(r.get("sha256") for r in rows):
                if not plan_only and not defer_cleanup:
                    retire(video, manifest, config, state, channel())
                continue
            # Skip recordings already marked HOLD (unless manually promoted back to PUBLISH).
            held_row = next(
                (r for k, r in (state or {}).items() if k != "_meta" and isinstance(r, dict) and r.get("fingerprint") == fp),
                None,
            )
            if held_row and str(held_row.get("longform_status") or "").upper() == "HOLD":
                continue
            seconds, audio = _probe(video)
            if seconds <= 180 or not audio:
                continue
            remaining = seconds - sum(r["end"]-r["start"] for r in rows if r.get("sha256"))
            candidates.append((video, game, seconds, remaining, fp))
        except Exception as exc:
            print(f"Long-form check held for {video.name}: {type(exc).__name__}: {exc}")
            errors = 1

    # Finish interrupted work first, then prefer splits that can immediately reclaim space.
    candidates.sort(key=lambda c: (c[2] == c[3], c[2] <= 3600))
    for video, game, seconds, remaining, fp in candidates:
        print(f"{video.name} ({seconds/60:.1f} min)")
        try:
            require_space(remaining, out)
        except OSError as exc:
            print(exc)
            continue
        if plan_only:
            continue
        try:
            if not video.exists() or time.time() - video.stat().st_mtime < app.MIN_AGE_SECONDS:
                continue
            if video.resolve() != video or app.file_fingerprint(video) != fp:
                continue
            if channel_uploads.match(channel(), video, video.stem, app.media_info):
                print("Possible duplicate original. Holding.")
                continue
            with app.media_worker():
                existing = manifests.get(known.get(fp), [])
                if (existing[0].get("condensed") if existing else env_config.enable_longform_condenser()):
                    manifest, rows = produce_condensed(
                        video, game, out, config, state=state, state_file=STATE / app.LEDGER_FILENAME,
                    )
                    if manifest is None:
                        continue  # HOLD logged & recorded cleanly
                else:
                    manifest, rows = produce(video, game, out, config)
            # Rendering may take hours. Refresh live dates and duplicates before scheduling.
            videos = None
            if not defer_cleanup:
                retire(video, manifest, config, state, channel())
            if quota_hit:
                break
            upload_one(
                manifest, rows, config, state, channel(),
                cutoff_ist=cutoff_ist, measured_mbps=measured_mbps,
            )
            break
        except Exception as exc:
            print(f"Long-form edit held for {video.name}: {type(exc).__name__}: {exc}")
            errors = 1
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, nargs="?")
    parser.add_argument("--game")
    parser.add_argument("--minutes", type=int, default=50)
    parser.add_argument("--mic-stream", type=int, default=1)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--no-beep", action="store_true", help="Local render only")
    parser.add_argument("--defer-cleanup", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--nightly", action="store_true")
    modes.add_argument("--render-only", action="store_true")
    modes.add_argument("--plan-only", action="store_true", help="Offline discovery and capacity check only")
    modes.add_argument("--auto-upload-pending", action="store_true")
    modes.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    config = load_json(app.ROOT / "config.json")
    out = args.out_dir.absolute()
    if (out.drive != ROOT.drive or out.resolve() != out or DEFAULT_TMP_DIR.resolve() != DEFAULT_TMP_DIR
            or EXPORTS.resolve() != EXPORTS):
        parser.error("Use the project drive only. Redirected output folders are not allowed.")
    if args.plan_only:
        return nightly(config, app.load_state(STATE/app.LEDGER_FILENAME), out, plan_only=True)
    import msvcrt
    with (STATE/"run.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        state = app.load_state(STATE/app.LEDGER_FILENAME)
        if args.nightly or args.auto_upload_pending or args.render_only:
            if out != DEFAULT_OUT_DIR:
                parser.error("Automatic uploads use only the project schedule folder")
            return nightly(config, state, out, pending_only=args.auto_upload_pending, render_only=args.render_only,
                           defer_cleanup=args.defer_cleanup or args.render_only)
        if not args.video or not args.game or (args.no_beep and args.upload):
            parser.error("Provide video and --game. --no-beep is local only.")
        if not args.upload and out == DEFAULT_OUT_DIR:
            out = ROOT/"data"/"local-episodes"
        with app.media_worker():
            manifest, rows = produce(args.video, args.game, out, config, mic_stream=args.mic_stream,
                                     minutes=args.minutes, no_beep=args.no_beep)
        if args.upload:
            upload_one(manifest, rows, config, state, app.read_channel_uploads())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
