"""Build vertical reels from new recordings, using only local analysis."""
import argparse
import csv
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from threading import Timer
from uuid import uuid4

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT.parent / "AutoHighlights"))
from clipsurge.workload import check_render_space, media_worker
from auto_highlights import detect, load_feed_templates
import game_presets

VIDEO_TYPES = {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi"}
IGNORE_FOLDERS = {"desktop", "transition effects"}
MIN_AGE_SECONDS = 600


def media_info(source):
    raw = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,width,height", "-of", "json", str(source)], timeout=30)
    return json.loads(raw)


def basename(value):
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip(".-")[:75] or "recording"


def file_fingerprint(path):
    """Fast <2ms content fingerprint (size + first 64KB + last 64KB sha256) so moved/renamed files aren't duplicated."""
    p = Path(path)
    sz = p.stat().st_size
    h = hashlib.sha256()
    h.update(str(sz).encode("ascii"))
    with p.open("rb") as fh:
        h.update(fh.read(65536))
        if sz > 65536:
            fh.seek(max(0, sz - 65536))
            h.update(fh.read(65536))
    return f"{sz}:{h.hexdigest()[:16]}"


def reel_digest(path):
    with Path(path).open("rb") as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def motion_scores(source):
    command = ["ffmpeg","-v","error","-nostdin","-threads","4","-i",str(source),"-an",
               "-vf","fps=2,scale=96:54:flags=area,format=gray","-threads","1","-f","rawvideo","-"]
    values, previous = [], None
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        while data := process.stdout.read(96*54):
            if len(data) != 96*54:
                raise RuntimeError("Incomplete video frame")
            frame = np.frombuffer(data, dtype=np.uint8).reshape(54,96)[8:46,12:84]
            if previous is not None:
                delta = float(np.mean(cv2.absdiff(previous,frame)))
                values.append(delta if delta < 42 else delta * 0.55)
            else:
                values.append(0.0)
            previous = frame
        if process.wait():
            raise RuntimeError("Motion analysis failed")
    return np.asarray(values)


def audio_scores(source):
    command = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(source), "-vn",
               "-ac", "1", "-ar", "4000", "-f", "s16le", "-"]
    batches = []
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        timeout = Timer(3600, process.kill)
        timeout.daemon = True
        timeout.start()
        try:
            while data := process.stdout.read(4000 * 256):
                samples = np.frombuffer(data[:len(data) // 4000 * 4000], dtype="<i2")
                if samples.size:
                    blocks = samples.astype(np.float32).reshape(-1, 2000)
                    batches.append(np.sqrt(np.mean(blocks * blocks, axis=1)) / 32768)
            if process.wait():
                raise RuntimeError("Audio analysis failed")
        finally:
            timeout.cancel()
    return np.concatenate(batches) if batches else np.empty(0, dtype=np.float32)


def scale_signal(signal):
    spread = float(np.percentile(signal,95) - np.median(signal))
    if spread < 1e-6:
        return np.zeros_like(signal)
    return np.clip((signal - np.median(signal)) / spread,0,2)


def general_candidates(source, has_audio, game):
    print(f"Scanning {game} for motion and audio peaks.", flush=True)
    motion = motion_scores(source)
    if len(motion) < 8:
        return []
    audio = audio_scores(source) if has_audio else np.zeros_like(motion)
    n = len(motion)
    audio = np.pad(audio[:n], (0, max(0, n - len(audio))), constant_values=np.median(audio) if len(audio) else 0)
    visual = scale_signal(motion)
    action = 0.55*visual + 0.45*np.convolve(visual,np.ones(5)/5,mode="same")
    sound = np.convolve(scale_signal(audio),np.ones(3)/3,mode="same")
    # For Genshin, sustained visual activity gets more weight than game music.
    visual_weight = 0.8 if "genshin" in game.casefold() else 0.65
    scores = visual_weight*action+(1-visual_weight)*sound
    candidates = []
    for index in np.argsort(scores)[::-1]:
        if scores[index] < 0.55 or motion[index] < 2 or index < 5 or index+3 >= n:
            continue
        # Isolated spikes are often menu transitions or abrupt camera cuts.
        nearby_motion = motion[index - 3:index + 4]
        if np.count_nonzero(nearby_motion >= 2) < 3:
            continue
        when = int(index)/2
        if any(abs(when-row["time"]) < 8 for row in candidates):
            continue
        candidates.append({"time":when,"confidence":float(scores[index])})
        if len(candidates) == 15:
            break
    return sorted(candidates,key=lambda row:row["time"])


def run_recording(source, game, output, previous=None):
    info = media_info(source)
    duration = float(info["format"]["duration"])
    video = next((s for s in info["streams"] if s["codec_type"] == "video"),None)
    if not video or duration < game_presets.MIN_SECONDS:
        return "skipped", None
    normalized = " ".join(game.casefold().replace("-", " ").replace("_", " ").split())
    preset_game = {"delta force":"delta-force", "genshin impact":"genshin-impact", "fortnite":"fortnite", "world war z":"world-war-z"}.get(normalized)
    has_audio = any(stream["codec_type"] == "audio" for stream in info["streams"])
    if preset_game == "delta-force":
        if video["width"] * 9 != video["height"] * 16:
            print("Delta Force kill-feed detection requires a 16:9 recording.", flush=True)
            return "no-highlights", None
        print("Scanning for masterDARK on the attacker side of the kill feed.", flush=True)
        kills = detect(source, load_feed_templates(ROOT.parent / "AutoHighlights"))
        reels = game_presets.delta_force_reels(kills, duration)
        if not reels:
            return "no-highlights", None
        rendered = []
        for index, cuts in enumerate(reels, start=1):
            folder = output / f"short-{index:02d}"
            folder.mkdir(parents=True)
            final = folder / "gameplay-reel.mp4"
            title = game_presets.short_title(source, "kill-montage", index - 1)
            for cut in cuts:
                print(f"Short {index}, fight: {cut['start']:.2f}s-{cut['end']:.2f}s ({cut['kill_cues']} kill-feed cues)", flush=True)
            game_presets.render_delta_force(source, final, cuts)
            length = float(media_info(final)["format"]["duration"])
            if not game_presets.MIN_SECONDS <= length <= game_presets.MAX_SECONDS:
                raise RuntimeError(f"Montage duration out of range: {length:.2f}s")
            (folder / "source.json").write_text(json.dumps({
                "source": str(source), "game": game, "mode": "kill-montage",
                "title": title, "length": length, "cuts": cuts,
                "selection_reason": "Repeated attacker-side masterDARK feed matches",
            }, indent=2), encoding="utf-8")
            rendered.append(str(final))
        return "awaiting-upload", rendered
    if preset_game:
        if duration < game_presets.MIN_SECONDS or video["width"]*9 < video["height"]*5:
            return "skipped", None
        action = general_candidates(source,has_audio,game)
        selection = game_presets.plan(source,preset_game,duration,action,previous)
        if not selection:
            return "no-highlights", None
        mode,title,start,length = selection
        if preset_game == "genshin-impact":
            title = game_presets.short_title(source, mode)
        output.mkdir(parents=True)
        final = output/"gameplay-reel.mp4"
        print(f"Preset: {mode}, source {start:.1f}s for {length}s.",flush=True)
        game_presets.render(source,final,start,length)
        actual = float(media_info(final)["format"]["duration"])
        if not game_presets.MIN_SECONDS <= actual <= game_presets.MAX_SECONDS:
            raise RuntimeError(f"Preset render duration out of range: {actual:.2f}s")
        reasons = {
            "victory-royale": "Victory Royale banner",
            "elimination-streak": "Multiple distinct elimination banners",
            "elimination-with-context": "Elimination banner",
            "mission-result": "Mission completion banner",
            "big-damage": "Large combat-area number near an action peak",
            "verified-damage": "Combat-area number confirmed on adjacent frames",
            "quest-complete": "Quest or challenge completion banner",
            "story-or-event": "Completion text or lower-screen dialogue",
            "combat-burst": "Motion and audio only",
            "arena-action": "Motion and audio only",
        }
        needs_review = mode in {"combat-burst", "arena-action", "story-or-event", "big-damage"}
        (output/"source.json").write_text(json.dumps({"source":str(source),"game":game,
            "mode":mode,"title":title,"start":start,"length":actual,
            "selection_reason":reasons[mode], "review_required":needs_review},indent=2),encoding="utf-8")
        return ("highlight-needs-review" if needs_review else "awaiting-upload"), str(final)
    candidates = general_candidates(source,has_audio,game)
    if not candidates:
        return "no-highlights", None
    output.mkdir(parents=True)
    peak = max(candidates, key=lambda candidate: candidate["confidence"])["time"]
    length = min(65, int(duration))
    start = max(0, min(peak - 15, duration - length))
    final = output / "gameplay-reel.mp4"
    game_presets.render(source, final, start, length)
    actual = float(media_info(final)["format"]["duration"])
    if not game_presets.MIN_SECONDS <= actual <= game_presets.MAX_SECONDS:
        raise RuntimeError(f"Reel duration out of range: {actual:.2f}s")
    (output / "source.json").write_text(json.dumps({
        "source": str(source), "game": game, "mode": "motion-and-audio",
        "start": start, "length": actual,
        "selection_reason": "Motion and audio only", "review_required": True,
    }, indent=2), encoding="utf-8")
    return "highlight-needs-review", str(final)


def write_history_csv(state_dir, state):
    """Write an Excel-friendly upload-history.csv ledger of every recording and standalone long-form video."""
    csv_path = state_dir / "upload-history.csv"
    tmp = csv_path.with_suffix(".tmp")
    fields = ["date", "video_type", "game", "filename", "status", "full_uploaded", "short_uploaded",
              "full_youtube_url", "short_youtube_url", "source_exists", "source_path", "full_upload_attempt", "upload_error"]
    rows = []
    for key, item in state.items():
        if key == "_meta" or not isinstance(item, dict):
            continue
        src_str = item.get("source_path") or key
        vtype = item.get("video_type") or "gameplay_recording"
        full_id = item.get("full_youtube_id") or ""
        short_id = item.get("youtube_id") or ""
        rows.append({
            "date": item.get("date") or "",
            "video_type": vtype,
            "game": item.get("game") or "",
            "filename": Path(src_str).name,
            "status": item.get("status") or "",
            "full_uploaded": "yes" if full_id else "no",
            "short_uploaded": "n/a" if vtype == "long_form_highlight" else ("yes" if short_id else "no"),
            "full_youtube_url": f"https://www.youtube.com/watch?v={full_id}" if full_id else "",
            "short_youtube_url": f"https://www.youtube.com/shorts/{short_id}" if short_id else "",
            "source_exists": "yes" if Path(src_str).is_file() else "deleted",
            "source_path": src_str,
            "full_upload_attempt": item.get("full_upload_attempt", ""),
            "upload_error": item.get("upload_error", ""),
        })
    rows.sort(key=lambda r: (r["date"], r["game"], r["filename"]), reverse=True)
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(csv_path)


def save_state(state_path, state):
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state,indent=2),encoding="utf-8")
    tmp.replace(state_path)


def run_nightly(input_root, output_root, state_dir, minimum_age, allow_upload):
    state_file = state_dir / "processed.json"
    try:
        return _run_nightly(input_root, output_root, state_dir, minimum_age, allow_upload)
    finally:
        if state_file.is_file():
            try:
                write_history_csv(state_dir, json.loads(state_file.read_text(encoding="utf-8")))
            except OSError as exc:
                print(f"Upload history CSV could not be refreshed: {exc}", file=sys.stderr, flush=True)


def _run_nightly(input_root, output_root, state_dir, minimum_age, allow_upload):
    import youtube_upload
    config = json.loads((ROOT/"config.json").read_text(encoding="utf-8-sig"))
    preview_only = {str(Path(name).resolve()).casefold() for name in config.get("preview_only", [])}
    privacy = config["youtube_privacy"]
    if privacy not in {"private","unlisted","public"}:
        raise ValueError("Invalid YouTube privacy setting")
    state_file = state_dir/"processed.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    meta = state.setdefault("_meta", {})
    daily_full = meta.setdefault("full_uploads_by_date", {})
    daily_attempts = meta.setdefault("upload_attempts_by_pacific_date", {})
    upload_full = bool(config.get("upload_full_video", False))
    full_privacy = config.get("full_video_privacy", privacy)
    if full_privacy not in {"private", "unlisted", "public"}:
        raise ValueError("Invalid full_video_privacy setting")
    full_playlist = config.get("full_video_playlist", "Recording")
    long_form_playlist = config.get("long_form_playlist", "Highlights")
    long_form_folders = {f.casefold() for f in config.get("long_form_folders", ["Long Form", "Top 10", "Compilations"])}
    daily_limit = int(config.get("daily_upload_attempt_limit", 100))
    max_shorts = int(config.get("max_shorts_per_day", 3))
    daily_shorts = meta.setdefault("shorts_by_date", {})
    pacific = ZoneInfo("America/Los_Angeles")
    max_full_per_day = int(config.get("max_full_uploads_per_day", 1) or 1)
    today_key = time.strftime("%Y-%m-%d")
    excluded_paths = preview_only | {
        str(Path(name).resolve()).casefold() for name in config.get("never_upload", [])
    }
    saved_exclusions = set(meta.get("excluded_fingerprints", ()))
    blocked_fps = saved_exclusions.copy()
    for path in config.get("preview_only", []) + config.get("never_upload", []):
        if Path(path).is_file():
            blocked_fps.add(file_fingerprint(path))
    for item in state.values():
        if not isinstance(item, dict) or not item.get("fingerprint") or not item.get("source_path"):
            continue
        if str(Path(item["source_path"]).resolve()).casefold() in excluded_paths:
            blocked_fps.add(item["fingerprint"])
    meta["excluded_fingerprints"] = sorted(blocked_fps)
    upload_failed = False

    def excluded(key, item):
        parent_key = item.get("recording_key") or key
        parent = state.get(parent_key, {})
        source = item.get("source_path") or parent.get("source_path") or parent_key
        return (parent_key in excluded_paths or str(Path(source).resolve()).casefold() in excluded_paths
                or item.get("never_upload") or parent.get("never_upload")
                or item.get("fingerprint") in blocked_fps or parent.get("fingerprint") in blocked_fps)

    def reserve_upload():
        quota_day = datetime.now(pacific).date().isoformat()
        used = int(daily_attempts.get(quota_day, 0))
        if used >= daily_limit:
            print(f"Daily upload attempt limit reached ({used}/{daily_limit}).", flush=True)
            return False
        daily_attempts[quota_day] = used + 1
        return True

    known_fps = {
        item["fingerprint"]: item for item in state.values()
        if isinstance(item, dict) and item.get("fingerprint")
    }
    found = processed = 0
    if not input_root.is_dir():
        raise FileNotFoundError(input_root)

    # Scan new files and render Shorts before uploading.
    for source in sorted(input_root.rglob("*")):
        relative = source.relative_to(input_root)
        if len(relative.parts) < 2 or relative.parts[0].casefold() in IGNORE_FOLDERS:
            continue
        if source.suffix.casefold() not in VIDEO_TYPES or not source.is_file():
            continue
        stat = source.stat()
        if time.time() - stat.st_mtime < minimum_age:
            continue
        identity = str(source.resolve()).casefold()
        if identity in excluded_paths:
            continue
        version = [stat.st_size,stat.st_mtime_ns]
        if state.get(identity,{}).get("version") == version:
            continue
        fp = file_fingerprint(source)
        if fp in blocked_fps:
            continue
        if fp in known_fps:
            prior_recording = known_fps[fp]
            prior_source = prior_recording.get("source_path")
            if prior_source and (not Path(prior_source).is_file() or file_fingerprint(prior_source) != fp):
                prior_recording["source_path"] = str(source.resolve())
                for item in state.values():
                    if isinstance(item, dict) and item.get("source_path") == prior_source:
                        if item.get("recording_key") and item.get("version") == prior_recording.get("version"):
                            item["source_path"] = prior_recording["source_path"]
                save_state(state_file, state)
            continue
        if identity in state:
            # A replacement at the same path gets its own record and upload history.
            identity = f"{identity}#{fp}"
        found += 1
        top_folder = relative.parts[0]
        if top_folder.casefold() in long_form_folders:
            # Standalone edited long-form video (e.g. Top 10 / 10-min compilation)
            game = relative.parts[1] if len(relative.parts) >= 3 else top_folder
            state[identity] = {
                "version": version,
                "fingerprint": fp,
                "never_upload": not allow_upload,
                "date": today_key,
                "source_path": str(source.resolve()),
                "video_type": "long_form_highlight",
                "status": "long_form_pending",
                "reel": None,
                "game": game,
                "preset": "long_form",
            }
            known_fps[fp] = state[identity]
            save_state(state_file, state)
            processed += 1
            print(f"Queued long-form video for Phase 2: {relative}", flush=True)
            continue

        game = top_folder
        target = output_root / basename(game) / (basename(source.stem)+"-"+uuid4().hex[:8])
        try:
            print(f"Processing {relative}",flush=True)
            prior = next((item.get("preset") for item in reversed(list(state.values()))
                          if isinstance(item, dict) and item.get("game") == game and item.get("preset")),None)
            with media_worker():
                check_render_space(target)
                result, rendered = run_recording(source, game, target, prior)
            reels = rendered if isinstance(rendered, list) else ([rendered] if rendered else [])
            reel = reels[0] if reels else None
            metadata = json.loads((Path(reel).parent/"source.json").read_text(encoding="utf-8")) if reel else {}
            state[identity] = {
                "version": version,
                "fingerprint": fp,
                "never_upload": not allow_upload,
                "date": today_key,
                "source_path": str(source.resolve()),
                "video_type": "gameplay_recording",
                "status": result,
                "reel": reel,
                "reel_fingerprint": reel_digest(reel) if reel else None,
                "game": game,
                "preset": metadata.get("mode"),
            }
            for index, extra in enumerate(reels[1:], start=2):
                state[f"{identity}#{target.name}-{index}"] = {
                    **state[identity], "reel": extra, "recording_key": identity,
                    "fingerprint": None,
                    "reel_fingerprint": reel_digest(extra),
                }
            known_fps[fp] = state[identity]
            save_state(state_file,state)
            processed += 1
        except Exception as exc:
            print(f"{relative}: failed; will retry next run: {exc}",file=sys.stderr,flush=True)

    if blocked_fps != saved_exclusions:
        save_state(state_file, state)
    publishing = allow_upload and youtube_upload.ready()
    credentials_needed = any(
        key != "_meta" and isinstance(item, dict) and not excluded(key, item)
        and (item.get("status") == "awaiting-upload" or
             (upload_full and not item.get("full_youtube_id") and not item.get("recording_key")
              and item.get("full_upload_attempt") in (None, "started", "retry")
              and (item.get("status") == "long_form_pending" or item.get("youtube_id"))))
        for key, item in state.items()
    )
    if allow_upload and not publishing and credentials_needed:
        print("YouTube authorization is missing. Run the authorization command to reconnect.", file=sys.stderr, flush=True)
        upload_failed = True

    # Publish source recordings before their derived Shorts.
    if upload_full and publishing:
        sources_with_reels = {
            item["recording_key"] for item in state.values()
            if isinstance(item, dict) and item.get("recording_key") and item.get("reel")
            and item.get("status") != "highlight-needs-review"
        }
        pending_long = [
            (k, it) for k, it in state.items()
            if k != "_meta" and isinstance(it, dict) and not it.get("full_youtube_id") and not it.get("recording_key")
            and not excluded(k, it)
            and (it.get("full_upload_attempt") in (None, "retry") or
                 (it.get("full_upload_attempt") == "started" and it.get("full_session")))
            and (it.get("video_type") == "long_form_highlight"
                 or (it.get("reel") and it.get("status") not in {"highlight-needs-review", "reel-changed"}) or k in sources_with_reels or bool(it.get("youtube_id")))
        ]
        # Prioritize recordings with derived Shorts, then standalone highlights.
        pending_long.sort(key=lambda kv: (1 if kv[1].get("video_type") == "long_form_highlight" else 0, kv[1].get("date") or ""))
        for key, item in pending_long:
            upload_date = time.strftime("%Y-%m-%d")
            used_full = int(daily_full.get(upload_date, 0))
            if max_full_per_day > 0 and used_full >= max_full_per_day:
                print(f"Daily long-form upload limit ({max_full_per_day}/day) reached for {today_key}; remaining deferred to next day.", flush=True)
                break
            src_path = Path(item.get("source_path") or key)
            if not src_path.is_file():
                continue
            stat = src_path.stat()
            if (item.get("version") and [stat.st_size, stat.st_mtime_ns] != item["version"]
                    and (not item.get("fingerprint") or file_fingerprint(src_path) != item["fingerprint"])):
                print(f"Original recording changed; holding full upload: {src_path.name}", flush=True)
                continue
            is_highlight = item.get("video_type") == "long_form_highlight"
            pl_name = long_form_playlist if is_highlight else full_playlist
            game = item.get("game") or src_path.parent.name
            meta_json = {}
            if item.get("reel"):
                sj = Path(item["reel"]).parent / "source.json"
                if sj.is_file():
                    meta_json = json.loads(sj.read_text(encoding="utf-8"))
            if not item.get("full_session") and not reserve_upload():
                break
            item["full_upload_attempt"] = "started"
            save_state(state_file, state)

            def record_full_id(video_id):
                item["full_youtube_id"] = video_id
                if is_highlight:
                    item["status"] = "long_form_uploaded"
                elif item.get("youtube_id"):
                    item["status"] = "fully_uploaded"
                item.pop("full_upload_attempt", None)
                item.pop("full_session", None)
                item.pop("upload_error", None)
                daily_full[upload_date] = used_full + 1
                save_state(state_file, state)

            def save_full_session(uri):
                item["full_session"] = uri
                save_state(state_file, state)

            try:
                print(f"Uploading {'long-form highlight' if is_highlight else 'full recording'}: {src_path.name}", flush=True)
                full_id = youtube_upload.upload_full_video(
                    src_path,
                    game,
                    privacy=full_privacy,
                    playlist_name=pl_name,
                    title=src_path.stem,
                    thumb_timestamp=meta_json.get("start"),
                    work_dir=Path(item["reel"]).parent if item.get("reel") else None,
                    on_uploaded=record_full_id,
                    session_uri=item.get("full_session"),
                    save_session=save_full_session,
                )
                if not item.get("full_youtube_id"):
                    record_full_id(full_id)
                if is_highlight:
                    item["status"] = "long_form_uploaded"
                elif item.get("youtube_id"):
                    item["status"] = "fully_uploaded"
                related = [item]
                for short in state.values():
                    if (isinstance(short, dict) and short.get("recording_key") == key
                            and short.get("version") == item.get("version")):
                        short["full_youtube_id"] = full_id
                        if short.get("youtube_id"):
                            short["status"] = "fully_uploaded"
                        related.append(short)
                save_state(state_file, state)
                print(f"Uploaded long-form ({full_privacy}, playlist '{pl_name}'): https://www.youtube.com/watch?v={full_id}", flush=True)
                for short in related:
                    if not short.get("youtube_id"):
                        continue
                    print(
                        f"Set Related video in Studio: https://studio.youtube.com/video/{short['youtube_id']}/edit "
                        f"(source video ID: {full_id})",
                        flush=True,
                    )
                    try:
                        youtube_upload.link_full_video_in_short(short["youtube_id"], full_id)
                    except Exception as exc:
                        print(f"Could not update Short description ({type(exc).__name__}): {exc}", file=sys.stderr, flush=True)
            except Exception as exc:
                upload_failed = True
                if not item.get("full_youtube_id"):
                    item["full_upload_attempt"] = youtube_upload.upload_failure(exc, bool(item.get("full_session")))
                    item["upload_error"] = type(exc).__name__
                    save_state(state_file, state)
                print(f"Long-form upload failed ({type(exc).__name__}); state: {item.get('full_upload_attempt', 'uploaded')}", file=sys.stderr, flush=True)

    # Publish Shorts once their source recording has a YouTube ID.
    if publishing:
        for key, item in list(state.items()):
            if key == "_meta" or not isinstance(item, dict):
                continue
            if item.get("video_type") == "long_form_highlight" or item.get("youtube_id"):
                continue
            reel = item.get("reel")
            if not reel or not Path(reel).is_file():
                continue
            resumable = item.get("status") == "upload-started" and item.get("short_session")
            if excluded(key, item) or (item.get("status") != "awaiting-upload" and not resumable):
                continue
            expected_fingerprint = item.get("reel_fingerprint")
            actual_fingerprint = (file_fingerprint(reel) if expected_fingerprint and ":" in expected_fingerprint
                                  else reel_digest(reel))
            if expected_fingerprint and expected_fingerprint != actual_fingerprint:
                item["status"] = "reel-changed"
                item["upload_error"] = "Rendered file changed"
                print(f"Rendered file changed; holding Short: {Path(reel).name}", file=sys.stderr, flush=True)
                save_state(state_file, state)
                upload_failed = True
                continue
            item["reel_fingerprint"] = actual_fingerprint
            parent = state.get(item.get("recording_key"), {})
            if parent.get("version") == item.get("version") and parent.get("full_youtube_id"):
                item["full_youtube_id"] = parent["full_youtube_id"]
            if upload_full and not item.get("full_youtube_id"):
                print(f"Waiting for the full recording before uploading {Path(reel).name}.", flush=True)
                continue
            upload_date = time.strftime("%Y-%m-%d")
            short_count = int(daily_shorts.get(upload_date, 0))
            if max_shorts > 0 and short_count >= max_shorts:
                print("Daily Shorts limit reached.", flush=True)
                break
            if not item.get("short_session") and not reserve_upload():
                break
            item["status"] = "upload-started"
            save_state(state_file, state)
            def save_short_session(uri):
                item["short_session"] = uri
                save_state(state_file, state)

            try:
                video_id = youtube_upload.upload(
                    Path(reel), item.get("game") or "Gaming", privacy,
                    full_video_id=item.get("full_youtube_id"),
                    session_uri=item.get("short_session"), save_session=save_short_session,
                )
            except Exception as exc:
                upload_failed = True
                outcome = youtube_upload.upload_failure(exc, bool(item.get("short_session")))
                item["status"] = {"retry": "awaiting-upload", "review": "upload-needs-review",
                                  "invalid": "upload-invalid"}[outcome]
                item["upload_error"] = type(exc).__name__
                save_state(state_file, state)
                print(f"YouTube Short upload failed ({type(exc).__name__}); state: {item['status']}", file=sys.stderr, flush=True)
                continue
            item["youtube_id"] = video_id
            item.pop("short_session", None)
            item.pop("upload_error", None)
            daily_shorts[upload_date] = short_count + 1
            item["status"] = ("fully_uploaded" if (item.get("full_youtube_id") or not upload_full) else "short_only (full_pending)")
            save_state(state_file, state)
            print(f"Uploaded Short ({privacy}): https://www.youtube.com/shorts/{video_id}", flush=True)
            if item.get("full_youtube_id"):
                print(
                    f"Set Related video in Studio: https://studio.youtube.com/video/{video_id}/edit "
                    f"(source video ID: {item['full_youtube_id']})",
                    flush=True,
                )

    if not found and not any(k != "_meta" and isinstance(v, dict) and not v.get("full_youtube_id") for k, v in state.items()):
        print("No new settled gameplay recordings.",flush=True)
    unresolved = [item for key, item in state.items() if isinstance(item, dict)
                  and key != "_meta" and not excluded(key, item)
                  and (item.get("status") == "upload-needs-review"
                       or (item.get("status") == "upload-started" and not item.get("short_session"))
                       or item.get("full_upload_attempt") in {"review", "needs-review"}
                       or (item.get("full_upload_attempt") == "started" and not item.get("full_session")))]
    if allow_upload and unresolved:
        print(f"{len(unresolved)} upload(s) have uncertain outcomes. Check YouTube Studio before retrying.", file=sys.stderr, flush=True)
        upload_failed = True
    if upload_failed or processed < found:
        return 1
    return 0


def main():
    import msvcrt

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,default=Path(r"E:\Gaming Videos"))
    parser.add_argument("--output",type=Path,default=ROOT/"exports")
    parser.add_argument("--state",type=Path,default=ROOT/"state")
    parser.add_argument("--minimum-age",type=int,default=MIN_AGE_SECONDS)
    parser.add_argument("--local-only", action="store_true",
                        help="Keep new recordings and reels out of the automatic upload queue")
    parser.add_argument("--approve-reel", type=Path,
                        help="Queue a specific review-only reel for the next scheduled run")
    args = parser.parse_args()
    args.state.mkdir(parents=True,exist_ok=True)
    with (args.state/"run.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print("Another gameplay scan is already running.")
            return 0
        if args.approve_reel:
            if args.local_only:
                parser.error("--approve-reel cannot be combined with --local-only")
            state_file = args.state / "processed.json"
            state = json.loads(state_file.read_text("utf-8")) if state_file.is_file() else {}
            for item in state.values():
                if (isinstance(item, dict) and item.get("reel")
                        and Path(item["reel"]).resolve() == args.approve_reel.resolve()
                        and item.get("status") == "highlight-needs-review"
                        and not item.get("never_upload")):
                    item["status"] = "awaiting-upload"
                    save_state(state_file, state)
                    return 0
            parser.error("No eligible review-only reel matches that path")
        return run_nightly(args.input,args.output,args.state,args.minimum_age,not args.local_only)


if __name__ == "__main__":
    raise SystemExit(main())
