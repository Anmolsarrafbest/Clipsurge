"""Build vertical reels from new recordings, using only local analysis."""
import argparse
import csv
import errno
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
for _path in (ROOT.parent, ROOT.parent / "AutoHighlights", ROOT / "delta", ROOT / "analytics", ROOT / "tools"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
from clipsurge.video_gpu import accelerated
from clipsurge.workload import MediaWorkerBusy, check_render_space, media_worker, watched_ffmpeg
from auto_highlights import detect, load_feed_templates
import game_presets
import publication_gate
import long_form_slots
import content_modes
import short_titles
import analytics_feedback
import shorts_experiment
import shorts_inventory
import delta_pair
import delta_footage
import channel_uploads
from upload_ledger import LEDGER_FILENAME, load_state, save_state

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


@accelerated
def motion_scores(source):
    command = ["ffmpeg","-v","error","-nostdin","-threads","4","-i",str(source),"-an",
               "-vf","fps=2,scale=96:54:flags=area,format=gray","-threads","1","-f","rawvideo","-"]
    values, previous = [], None
    with watched_ffmpeg(command, "Motion scan") as (process, advance):
        while data := process.stdout.read(96*54):
            advance()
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
    with watched_ffmpeg(command, "Audio scan") as (process, advance):
        while data := process.stdout.read(4000 * 256):
            advance()
            samples = np.frombuffer(data[:len(data) // 4000 * 4000], dtype="<i2")
            if samples.size:
                blocks = samples.astype(np.float32).reshape(-1, 2000)
                batches.append(np.sqrt(np.mean(blocks * blocks, axis=1)) / 32768)
    if process.returncode:
        raise RuntimeError("Audio analysis failed")
    return np.concatenate(batches) if batches else np.empty(0, dtype=np.float32)


def scale_signal(signal):
    spread = float(np.percentile(signal,95) - np.median(signal))
    if spread < 1e-6:
        # A short fight can occupy less than 5% of an otherwise still recording.
        spread = float(np.max(signal) - np.median(signal))
        if spread < 1e-6:
            return np.zeros_like(signal)
    return np.clip((signal - np.median(signal)) / spread,0,2)


def general_candidates(source, has_audio, game, *, activity=None, limit=15):
    print(f"Scanning {game} for visual events.",flush=True)
    motion = motion_scores(source)
    if len(motion) < 8:
        return []
    n = len(motion)
    visual = scale_signal(motion)
    scores = .55*visual+.45*np.convolve(visual,np.ones(5)/5,mode="same")
    if activity is not None:
        # Reuse the scan for whole-window scoring. Loud audio over a still
        # picture contributes no activity to a clip.
        activity.extend(np.where(motion >= 2, np.minimum(scores, 1), 0).tolist())
    candidates = []
    for index in np.argsort(-scores, kind="stable"):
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
        if len(candidates) == limit:
            break
    return sorted(candidates,key=lambda row:row["time"])


def cut_metadata(start, *, cue=None, hit=None, payoff=None, variant=None, experiment=False):
    def offset(timestamp):
        return round(max(0, timestamp - start), 3) if timestamp is not None else None

    return {
        "lead_seconds": offset(cue), "first_hit_offset": offset(hit), "payoff_offset": offset(payoff),
        "opening_variant": variant or "standard", "opening_experiment": experiment, "crop_mode": "centered-9:16",
    }


def render_genshin_challenge(source, game, output, scan, events, action, activity, duration, has_audio,
                             abyss_opening_index, preferred_abyss_opening):
    challenge = scan["challenge_type"]
    clips = game_presets.genshin_challenge_highlights(scan, *events, action, activity, duration)
    full_metadata = game_presets.genshin_challenge_metadata(challenge)
    full_metadata["challenge_type"] = challenge
    if clips:
        full_metadata["full_thumbnail_timestamp"] = clips[0]["peak_seconds"]
    output.mkdir(parents=True)
    (output / "recording.json").write_text(json.dumps(full_metadata, indent=2), encoding="utf-8")
    print(f"Detected {game_presets.GENSHIN_CHALLENGES[challenge]} with {len(clips)} qualifying Shorts.", flush=True)
    rendered = []
    for index, clip in enumerate(clips, start=1):
        folder = output / f"short-{index:02d}"
        folder.mkdir()
        final = folder / "gameplay-reel.mp4"
        print(f"Short {index}: source {clip['start']:.1f}s for {clip['length']:.1f}s.", flush=True)
        game_presets.render(source, final, clip["start"], clip["length"], challenge=True, has_audio=has_audio,
                            hook="Bhai, ye challenge paar hoga?")
        actual = float(media_info(final)["format"]["duration"])
        if not 10 <= actual <= 18:
            raise RuntimeError(f"Challenge Short duration out of range: {actual:.2f}s")
        metadata = game_presets.genshin_challenge_metadata(challenge, clip)
        opening = cut_metadata(
            clip["start"], cue=clip["first_cue_seconds"], hit=clip["first_hit_seconds"],
            payoff=clip["peak_seconds"], variant=clip.get("opening_variant"),
            experiment=clip.get("opening_experiment", False),
        )
        (folder / "source.json").write_text(json.dumps({
            "source": str(source), "game": game, "mode": challenge,
            "challenge_type": challenge, "start": clip["start"], "length": actual,
            "ranking": clip, **metadata, **opening,
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        rendered.append(str(final))
    return ("awaiting-upload" if rendered else "challenge-full-pending"), rendered


def run_recording(source, game, output, previous=None, *, upcoming_materials=None,
                  abyss_opening_index=0, preferred_abyss_opening=None, delta_hits=None):
    info = media_info(source)
    duration = float(info["format"]["duration"])
    video = next((s for s in info["streams"] if s["codec_type"] == "video"),None)
    if not video or duration < game_presets.MIN_SECONDS:
        return "skipped", None
    normalized = " ".join(game.casefold().replace("-", " ").replace("_", " ").split())
    preset_game = {"delta force":"delta-force", "genshin impact":"genshin-impact", "fortnite":"fortnite", "world war z":"world-war-z"}.get(normalized)
    has_audio = any(stream["codec_type"] == "audio" for stream in info["streams"])
    if content_modes.mode_for(game)==content_modes.COOP:
        # Raw co-op is never eligible for silent motion-based editing.
        return "highlight-needs-review", None
    if preset_game == "delta-force":
        if video["width"] * 9 != video["height"] * 16:
            print("Delta Force kill-feed detection requires a 16:9 recording.", flush=True)
            return "no-highlights", None
        print("Scanning for masterDARK on the attacker side of the kill feed.", flush=True)
        kills = delta_hits if delta_hits is not None else detect(source, load_feed_templates(ROOT.parent / "AutoHighlights"))
        reels = game_presets.delta_force_reels(kills, duration)
        if not reels:
            return "no-highlights", None
        full_title, full_thumbnail_timestamp = game_presets.delta_force_full_heading(reels)
        rendered = []
        from clipsurge import env_config
        use_llm = env_config.head_shorts_editor_llm(False)
        for index, cuts in enumerate(reels, start=1):
            for cut in cuts:
                print(f"Short {index}, fight: {cut['start']:.2f}s-{cut['end']:.2f}s ({cut['kill_cues']} kill-feed cues)", flush=True)
            editorial = None
            if use_llm:
                import head_shorts_editor
                frame_notes = [
                    f"Delta Force Warfare kill-feed burst {c['start']:.1f}s-{c['end']:.1f}s ({c['kill_cues']} cues)"
                    for c in cuts
                ]
                ev = head_shorts_editor.evaluate_candidate(
                    mode="solo_silent",
                    game=game,
                    frame_notes=frame_notes,
                    source_duration=duration,
                    video_path=source,
                    window_start=cuts[0]["start"],
                    window_end=cuts[-1]["end"],
                    clip_id=f"{source.stem}-short-{index:02d}",
                )
                if ev.get("status") == "ok":
                    if ev.get("decision") == "REJECT":
                        print(f"Short {index} skipped by Head Shorts Editor: {ev.get('result', {}).get('reject_reason')}", flush=True)
                        continue
                    editorial = ev.get("result")
                elif ev.get("status") == "fallback_classic":
                    print(f"Short {index}: using classic Delta Force path (LLM outage fallback).", flush=True)
            folder = output / f"short-{index:02d}"
            folder.mkdir(parents=True, exist_ok=True)
            final = folder / "gameplay-reel.mp4"
            title = (editorial.get("youtube_title") if editorial else None) or game_presets.short_title(source, "kill-montage", index - 1)
            game_presets.render_delta_force(source, final, cuts, editorial=editorial)
            length = float(media_info(final)["format"]["duration"])
            if not game_presets.DELTA_MIN_SECONDS <= length <= game_presets.DELTA_MAX_SECONDS+.05:
                raise RuntimeError(f"Montage duration out of range: {length:.2f}s")
            (folder / "source.json").write_text(json.dumps({
                "source": str(source), "game": game, "mode": "kill-montage",
                "title": title, "length": length, "cuts": cuts,
                "full_title": full_title, "full_thumbnail_timestamp": full_thumbnail_timestamp,
                "selection_reason": "Repeated attacker-side masterDARK feed matches",
                **({"editorial": editorial} if editorial else {}),
                **cut_metadata(cuts[0]["start"], cue=cuts[0].get("first_cue"), hit=cuts[0].get("first_cue")),
            }, indent=2), encoding="utf-8")
            rendered.append(str(final))
        return ("awaiting-upload", rendered) if rendered else ("no-highlights", None)
    activity = []
    ranking = {}
    if preset_game:
        if duration < game_presets.MIN_SECONDS or video["width"]*9 < video["height"]*5:
            return "skipped", None
        action = general_candidates(source, has_audio, game, activity=activity)
        genshin_events = None
        if preset_game == "genshin-impact":
            scan = {}
            try:
                genshin_events = game_presets.genshin_cues(source, duration, action, challenge_scan=scan)
            except ImportError:
                print("Local OCR unavailable. Using motion candidates for review.", flush=True)
                genshin_events = ([], [])
            if scan.get("challenge_type"):
                return render_genshin_challenge(
                    source, game, output, scan, genshin_events, action, activity, duration, has_audio,
                    abyss_opening_index, preferred_abyss_opening,
                )
        selection = game_presets.plan(source, preset_game, duration, action, previous,
                                      activity=activity, details=ranking, genshin_events=genshin_events)
        if not selection:
            return "no-highlights", None
        mode,title,start,length = selection
        full_metadata = {}
        if preset_game == "genshin-impact":
            named_title, domain, tags = game_presets.genshin_clip_metadata(
                source, start, length, mode, upcoming_materials,
            )
            if domain:
                title = game_presets.short_title(source, "domain-farming")
                full_metadata["full_title"] = title
            else:
                title = named_title or game_presets.short_title(source, mode)
                full_metadata["full_title"] = game_presets.genshin_full_title(
                    mode, ranking.get("verified_damage"), named_title,
                )
            if tags:
                full_metadata["tags"] = tags
        output.mkdir(parents=True)
        final = output/"gameplay-reel.mp4"
        print(f"Preset: {mode}, source {start:.1f}s for {length}s.",flush=True)
        game_presets.render(source,final,start,length,has_audio=has_audio,
                            hook=short_titles.scene_title(final,game,{"mode":mode,"title":title}))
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
            "combat-burst": "Visual motion only",
            "arena-action": "Visual motion only",
        }
        needs_review = mode in {"combat-burst", "arena-action", "story-or-event", "big-damage"}
        opening = cut_metadata(
            start, cue=ranking.get("first_cue_seconds"), hit=ranking.get("first_hit_seconds"),
            payoff=ranking.get("peak_seconds"),
        )
        (output/"source.json").write_text(json.dumps({"source":str(source),"game":game,
            "mode":mode,"title":title,"start":start,"length":actual,
            "selection_reason":reasons[mode], "ranking":ranking, "review_required":needs_review,
            **full_metadata, **opening},indent=2),encoding="utf-8")
        return ("highlight-needs-review" if needs_review else "awaiting-upload"), str(final)
    candidates = general_candidates(source, has_audio, game, activity=activity)
    window = game_presets.choose_window(duration, candidates, 65, lead=15,
                                        mode="visual-motion", activity=activity, details=ranking)
    if not window:
        return "no-highlights", None
    start, length = window
    from clipsurge import env_config
    use_llm = env_config.head_shorts_editor_llm(False)
    editorial = None
    if use_llm:
        import head_shorts_editor
        ev = head_shorts_editor.evaluate_candidate(
            mode="solo_silent",
            game=game,
            frame_notes=[f"{game} visual-motion highlight {start:.1f}s-{min(duration, start + length):.1f}s"],
            source_duration=duration,
            video_path=source,
            window_start=start,
            window_end=min(duration, start + length),
            clip_id=f"{source.stem}-general",
        )
        if ev.get("status") == "ok":
            if ev.get("decision") == "REJECT":
                print(f"General Short skipped by Head Shorts Editor: {ev.get('result', {}).get('reject_reason')}", flush=True)
                return "no-highlights", None
            editorial = ev.get("result")
        elif ev.get("status") == "fallback_classic":
            print(f"{game}: using classic visual-motion path (LLM outage fallback).", flush=True)
    output.mkdir(parents=True, exist_ok=True)
    final = output / "gameplay-reel.mp4"
    if editorial:
        import hinglish_captions, vertical_renderer
        raw_segs = editorial.get("segments") or [{"start_sec": start, "end_sec": min(duration, start + length)}]
        cuts = [
            {"path": str(source), "start": float(sg.get("start_sec", start)),
             "end": float(sg.get("end_sec", min(duration, start + length))),
             "x": int(video.get("width", 1920)) // 2, "y": int(video.get("height", 1080)) // 2,
             "audio": has_audio}
            for sg in raw_segs
        ]
        hook = hinglish_captions.to_roman(editorial.get("top_hook_text") or f"{game} OP moment")
        captions = [
            [float(c.get("relative_start_sec", 0.0)), float(c.get("relative_end_sec", 1.5)), 0,
             hinglish_captions.to_roman(c.get("text", ""))]
            for c in (editorial.get("silent_callouts") or [])
            if c.get("text")
        ]
        vertical_renderer.render(
            cuts, final, content_modes.SOLO, hook, captions, editorial=editorial,
        )
    else:
        game_presets.render(source, final, start, length, has_audio=has_audio)
    actual = float(media_info(final)["format"]["duration"])
    if not game_presets.MIN_SECONDS <= actual <= game_presets.MAX_SECONDS:
        raise RuntimeError(f"Reel duration out of range: {actual:.2f}s")
    (output / "source.json").write_text(json.dumps({
        "source": str(source), "game": game,
        "mode": "solo_silent" if editorial else "visual-motion",
        "title": (editorial.get("youtube_title") if editorial else None),
        "description": (editorial.get("youtube_description") if editorial else None),
        "start": start, "length": actual,
        "selection_reason": "Head Shorts Editor approved" if editorial else "Visual motion only",
        "ranking": ranking, "review_required": not bool(editorial),
        "editorial": editorial,
        **cut_metadata(start, cue=ranking.get("first_cue_seconds")),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return ("awaiting-upload" if editorial else "highlight-needs-review"), str(final)


def write_history_csv(state_dir, state):
    """Write an Excel-friendly upload-history.csv ledger of every recording and standalone long-form video."""
    csv_path = state_dir / "upload-history.csv"
    tmp = csv_path.with_suffix(".tmp")
    fields = ["date", "video_type", "game", "filename", "status", "full_uploaded", "short_uploaded",
              "full_youtube_url", "short_youtube_url", "source_exists", "source_path", "full_upload_attempt", "upload_error", "description_link", "link_error",
              "processing_error", "processing_attempts", "retry_date"]
    rows = []
    for key, item in state.items():
        if key == "_meta" or not isinstance(item, dict):
            continue
        src_str = item.get("source_path") or key
        vtype = item.get("video_type") or "gameplay_recording"
        full_id = item.get("full_youtube_id") or ""
        short_id = item.get("youtube_id") or ""
        for kind in ("short", "full"):
            match = item.get(kind + "_channel_match", {})
            if match.get("confirmed"):
                if kind == "short":
                    short_id = short_id or match["id"]
                else:
                    full_id = full_id or match["id"]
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
            "description_link": item.get("description_link", ""),
            "link_error": item.get("link_error", ""),
        })
    for failure in state.get("_meta", {}).get("processing_failures", {}).values():
        path = Path(failure["source_path"])
        rows.append({
            "date": failure["date"], "game": failure["game"], "filename": path.name,
            "status": "processing-retry" if failure["retry_date"] else "processing-needs-review",
            "source_path": str(path), "processing_error": failure["error"],
            "processing_attempts": failure["attempts"], "retry_date": failure["retry_date"],
        })
    rows.sort(key=lambda r: (r["date"], r["game"], r["filename"]), reverse=True)
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(csv_path)


def _is_priority(key, item, priority_paths):
    """Return 0 if item's source or reel matches any configured/CLI priority path, else 1."""
    if isinstance(item, dict) and item.get("pair_priority"):
        return 0
    if not priority_paths or key == "_meta" or not isinstance(item, dict):
        return 1
    for raw in (item.get("source_path") or key, item.get("reel")):
        if not raw:
            continue
        try:
            p = Path(raw).resolve()
        except Exception:
            continue
        for prio in priority_paths:
            if p == prio or prio in p.parents:
                return 0
    return 1


def shorts_only(config, source, fingerprint):
    """Match the original path or the same recording after a move or rename."""
    sources = config.get("shorts_only_sources", {})
    return (bool(fingerprint) and fingerprint in sources.values()) or any(
        Path(source).resolve() == Path(path).resolve() for path in sources
    )


def valid_edit(path, *, allow_any_length=False):
    info = media_info(path)
    duration = float(info["format"]["duration"])
    ok_len = duration >= 30 if allow_any_length else 600 <= duration <= 900
    return ok_len and any(s.get("width", 0) > s.get("height", 0) for s in info["streams"])


def upload_priority_now(priority_paths, state_dir):
    """Immediately upload specific file(s) or folder(s) via YouTube API without running the nightly queue."""
    import youtube_upload
    from googleapiclient.http import MediaFileUpload

    if not youtube_upload.ready():
        raise RuntimeError("YouTube is not connected. Run Connect-YouTube.bat first.")
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    privacy = config.get("youtube_privacy", "public")
    state_dir = Path(state_dir)
    state_file = state_dir / LEDGER_FILENAME
    state = load_state(state_file)
    known_fps = {
        item.get("fingerprint"): item for k, item in state.items()
        if k != "_meta" and isinstance(item, dict) and item.get("fingerprint")
    }

    targets = []
    for raw in priority_paths:
        p = Path(raw)
        if p.is_file() and p.suffix.casefold() in VIDEO_TYPES:
            targets.append(p)
        elif p.is_dir():
            targets.extend(f for f in sorted(p.rglob("*")) if f.is_file() and f.suffix.casefold() in VIDEO_TYPES)
    if not targets:
        print("No video files found in priority path(s).", flush=True)
        return 0

    with youtube_upload._client() as y:
        videos = read_channel_uploads()
        _, _, _, excluded = upload_exclusions(state, config)
        if channel_uploads.reconcile(videos, state, youtube_upload.reel_metadata, media_info, excluded):
            save_state(state_file, state)
        sent = set()

        for vid_path in targets:
            parts = vid_path.resolve().relative_to(ROOT.parent.resolve()).parts if vid_path.resolve().is_relative_to(ROOT.parent.resolve()) else ()
            if (len(parts) < 4 or parts[0] != "exports" or parts[2] not in {"Shorts", "Long Videos"}
                    or not (vid_path.parent / "source.json").is_file()):
                print(f"Skipping non-export: {vid_path.name}", flush=True)
                continue
            fp = file_fingerprint(vid_path)
            if shorts_only(config, vid_path, fp):
                print(f"Skipping Shorts-only recording: {vid_path.name}", flush=True)
                continue
            if fp in known_fps and (known_fps[fp].get("youtube_id") or known_fps[fp].get("full_youtube_id")):
                yt_id = known_fps[fp].get("youtube_id") or known_fps[fp].get("full_youtube_id")
                print(f"Already uploaded (fingerprint match): {vid_path.name} -> https://youtu.be/{yt_id}", flush=True)
                continue
            sj = vid_path.parent / "source.json"
            meta_j = json.loads(sj.read_text("utf-8")) if sj.is_file() else {}
            hint = f"{vid_path.parent.name} {vid_path.name}".casefold()
            game = meta_j.get("game") or (
                "Genshin Impact" if "genshin" in hint else
                "Delta Force" if "delta" in hint else
                "World War Z" if ("world war z" in hint or "wwz" in hint) else
                "Fortnite" if "fortnite" in hint else vid_path.parent.name
            )
            clean_stem = re.sub(r"^\d+[-_ ]*", "", vid_path.stem).replace("-", " ").replace("_", " ").strip()
            title = (meta_j.get("title") or (f"{clean_stem} | {game}" if game.casefold() not in clean_stem.casefold() else clean_stem))[:100]
            if game_presets.low_hit_title(title):
                print(f"Skipping low-damage clip: {vid_path.name}", flush=True)
                continue
            match = channel_uploads.match(videos, vid_path, title, media_info)
            if parts[2] == "Shorts":
                try:
                    title = youtube_upload.public_title(vid_path, game, meta_j)
                except ValueError as exc:
                    print(f"Short held (invalid title): {vid_path.name} ({exc})", flush=True)
                    continue
                match = match or channel_uploads.match_short_titles(
                    videos, vid_path, game, meta_j, title, media_info)
            if match or fp in sent:
                print(f"Skipping existing or possible duplicate: {vid_path.name}", flush=True)
                continue
            info = media_info(vid_path)
            vstream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
            dur = float(info["format"]["duration"])
            is_short = dur <= 180 and int(vstream.get("height", 0)) >= int(vstream.get("width", 1))
            if (is_short and parts[2] != "Shorts") or (not is_short and
                    (parts[2] != "Long Videos" or not valid_edit(vid_path) or not meta_j.get("cuts"))):
                print(f"Skipping ineligible priority video: {vid_path.name}", flush=True)
                continue
            if not publication_gate.transfer_allowed(vid_path):
                continue
            tag = "".join(c for c in game.title() if c.isalnum())
            if is_short:
                try:
                    desc = youtube_upload.short_description(vid_path, game, meta_j)
                    content_modes.validate(youtube_upload.vertical_renderer.probe(vid_path),content_modes.mode_for(game))
                    publication_gate.claim(vid_path,"priority",state_dir)
                except (ValueError,publication_gate.Held) as exc:
                    print(f"Short held: {exc}", flush=True)
                    continue
            else:
                desc = f"#{tag} #GamingHighlights"
                if not long_form_slots.claim(state_dir, vid_path, videos,
                        previous_uploads=state.get("_meta", {}).get("full_uploads_by_date", {}).get(
                            long_form_slots.today().isoformat(), 0)):
                    print("Long-form slot occupied. Priority video deferred.", flush=True)
                    continue
            print(f"Priority uploading: {vid_path.name} ({title})", flush=True)
            import httpx
            from google.auth.transport.requests import Request as GoogleAuthRequest

            creds = y._http.credentials
            if not creds.valid:
                creds.refresh(GoogleAuthRequest())
            headers = {"Authorization": f"Bearer {creds.token}", "Content-Type": "application/json; charset=UTF-8"}
            body = {
                "snippet": {"title": title, "description": desc, "categoryId": "20"},
                "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
            }
            fsize = vid_path.stat().st_size
            with httpx.Client(timeout=180.0) as hc:
                init = hc.post(
                    "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                    headers={**headers, "X-Upload-Content-Length": str(fsize), "X-Upload-Content-Type": "video/mp4"},
                    json=body,
                )
                init.raise_for_status()
                up_url = init.headers["Location"]
                chunk_sz = 16 * 1024 * 1024
                resp_json = None
                with vid_path.open("rb") as fh:
                    off = 0
                    while off < fsize:
                        chunk = fh.read(chunk_sz)
                        end_b = off + len(chunk) - 1
                        r = hc.put(
                            up_url,
                            headers={"Content-Range": f"bytes {off}-{end_b}/{fsize}", "Content-Type": "video/mp4"},
                            content=chunk,
                        )
                        if r.status_code in (200, 201):
                            resp_json = r.json()
                            break
                        if r.status_code != 308:
                            r.raise_for_status()
                        off += len(chunk)
                        print(f"  {vid_path.name}: {int(off * 100 / fsize)}%", flush=True)
            yt_id = resp_json["id"]
            sent.add(fp)
            channel_uploads.mark_sent(state, vid_path, yt_id, "short" if is_short else "full")
            url = f"https://www.youtube.com/shorts/{yt_id}" if is_short else f"https://www.youtube.com/watch?v={yt_id}"
            print(f"Uploaded ({privacy}): {url}", flush=True)
            key = str(vid_path.resolve()).casefold()
            stat = vid_path.stat()
            state[key] = {
                "version": [stat.st_size, stat.st_mtime_ns],
                "fingerprint": fp,
                "date": time.strftime("%Y-%m-%d"),
                "source_path": str(vid_path.resolve()),
                "video_type": "priority_short" if is_short else "long_form_highlight",
                ("uploaded_at" if is_short else "full_uploaded_at"): datetime.now(timezone.utc).isoformat(),
                "status": "uploaded" if is_short else "long_form_uploaded",
                "game": game,
                **({"youtube_id": yt_id} if is_short else {"full_youtube_id": yt_id}),
            }
            save_state(state_file, state)
            write_history_csv(state_dir, state)
    return 0


def run_nightly(input_root, output_root, state_dir, minimum_age, allow_upload, priority_uploads=None, only_video=None):
    state_file = state_dir / LEDGER_FILENAME
    state = load_state(state_file)
    try:
        return _run_nightly(input_root, output_root, state_file, state, minimum_age, allow_upload, priority_uploads=priority_uploads, only_video=only_video)
    finally:
        try:
            write_history_csv(state_dir, load_state(state_file))
        except OSError as exc:
            print(f"Upload history CSV could not be refreshed: {exc}", file=sys.stderr, flush=True)
        if allow_upload:
            try_refresh_queue(output_root, state_dir, date.today() + timedelta(days=1))
        try:
            if allow_upload:
                analytics_feedback.refresh(state, state_dir)
        except Exception as exc:
            print(f"Analytics refresh deferred ({type(exc).__name__}).", file=sys.stderr, flush=True)


def is_delta(game):
    return " ".join(re.split(r"[-_\s]+", (game or "").casefold())) == "delta force"


WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


def week_start_for(day, start_day=0):
    return day - timedelta(days=(day.weekday() - start_day) % 7)


def delta_week(path, start_day=0):
    # Capture date takes precedence over file transfers and sessions ending after midnight.
    match = re.search(r"\b(20\d\d)[.-](\d\d)[.-](\d\d)\b", path.stem)
    try:
        day = date(*map(int, match.groups())) if match else None
    except ValueError:
        day = None
    day = day or datetime.fromtimestamp(path.stat().st_mtime, ZoneInfo("Asia/Kolkata")).date()
    return week_start_for(day, start_day).isoformat()


def closed_delta_weeks(root, today, start, done, excluded, blocked, minimum_age, *, unsettled=None, start_day=0):
    cutoff = week_start_for(today, start_day).isoformat()
    groups, seen = {}, set()
    if unsettled is None:
        unsettled = set()
    for folder in root.iterdir():
        if not is_delta(folder.name) or not folder.is_dir():
            continue
        for source in sorted(folder.rglob("*")):
            if source.suffix.lower() not in VIDEO_TYPES or not source.is_file():
                continue
            path = source.resolve()
            if str(path).casefold() in excluded:
                continue
            week = delta_week(path, start_day=start_day)
            if week < start or week >= cutoff or week in done:
                continue
            if time.time() - path.stat().st_mtime < minimum_age:
                unsettled.add(week)
                continue
            fp = file_fingerprint(path)
            if fp in blocked or fp in seen:
                continue
            seen.add(fp)
            groups.setdefault(week, []).append(path)
    return [(k, groups[k]) for k in sorted(groups) if k not in unsettled]


def upload_exclusions(state, config):
    meta = state.get("_meta", {})
    trial_enabled = False  # Historical experiments remain readable, never enrolled.
    preview_only = {str(Path(name).resolve()).casefold() for name in config.get("preview_only", [])}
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

    def excluded(key, item):
        if game_presets.low_hit_title(item.get("title")):
            return True
        if item.get("experiment") and (not trial_enabled or item["experiment"] != shorts_inventory.TRIAL
                                       or item.get("original", "").casefold() in excluded_paths):
            return True
        if any(str(Path(p).resolve()).casefold() in excluded_paths
               or state.get(str(p).casefold(), {}).get("fingerprint") in blocked_fps
               for p in item.get("pair_sources", ())):
            return True
        parent_key = item.get("recording_key") or key
        parent = state.get(parent_key, {})
        source = item.get("source_path") or parent.get("source_path") or parent_key
        return (parent_key in excluded_paths or str(Path(source).resolve()).casefold() in excluded_paths
                or item.get("never_upload") or parent.get("never_upload")
                or item.get("fingerprint") in blocked_fps or parent.get("fingerprint") in blocked_fps)

    return excluded_paths, blocked_fps, saved_exclusions, excluded


def read_channel_uploads():
    import youtube_upload
    with youtube_upload._client() as api:
        return channel_uploads.fetch(api)


def sync_channel_queue(output, state_dir):
    import youtube_upload
    state_file = state_dir / LEDGER_FILENAME
    state = load_state(state_file)
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    _, _, _, excluded = upload_exclusions(state, config)
    videos = read_channel_uploads()
    print(f"Checked {len(videos)} channel uploads.")
    if channel_uploads.reconcile(videos, state, youtube_upload.reel_metadata, media_info, excluded):
        save_state(state_file, state)
    refresh_queue(output, state_dir)
    write_history_csv(state_dir, state)


def refresh_queue(output, state_dir, first_day=None):
    import queued_videos
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    state = load_state(state_dir / LEDGER_FILENAME)
    _, _, _, excluded = upload_exclusions(state, config)
    paths = [Path(p).resolve() for p in config.get("priority_uploads") or []]
    config["reserved_short_days"] = sorted(publication_gate.reserved(state_dir))
    entries = queued_videos.plan(state, config, output.resolve(), first_day or date.today(),
                                 excluded, lambda k, row: _is_priority(k, row, paths), shorts_only)
    queued_videos.sync(output.resolve(), state_dir, entries)
    print(f"Queued Videos refreshed ({len(entries)} videos, estimated upload dates).")


def try_refresh_queue(*args):
    try:
        refresh_queue(*args)
    except Exception as exc:
        print(f"Queue folder refresh failed ({exc})", file=sys.stderr, flush=True)


def _run_nightly(input_root, output_root, state_file, state, minimum_age, allow_upload, priority_uploads=None, only_video=None):
    import youtube_upload
    config = json.loads((ROOT/"config.json").read_text(encoding="utf-8-sig"))
    upcoming_materials = config.get("genshin_upcoming_materials", {})
    if not isinstance(upcoming_materials, dict) or any(
        not name.strip() or not isinstance(materials, list)
        or any(not isinstance(label, str) or not label.strip() for label in materials)
        for name, materials in upcoming_materials.items()
    ):
        raise ValueError("genshin_upcoming_materials must map character names to lists of material names.")
    privacy = config["youtube_privacy"]
    if privacy not in {"private","unlisted","public"}:
        raise ValueError("Invalid YouTube privacy setting")
    meta = state.setdefault("_meta", {})
    next_opening = int(meta.get("abyss_openings_assigned", 0))
    trial_enabled = False  # Historical experiments remain readable, never enrolled.
    experiment_days = meta.setdefault("experiment_shorts_by_date", {}) if trial_enabled else {}
    preferred_abyss_opening = (
        analytics_feedback.preferred_opening(state_file.parent) if config.get("auto_apply_analytics") is True else None
    )
    daily_full = meta.setdefault("full_uploads_by_date", {})
    daily_attempts = meta.setdefault("upload_attempts_by_pacific_date", {})
    upload_full = config.get("upload_edited_highlights", config.get("upload_full_video", False)) is True

    def full_allowed(key, item):
        if not upload_full or shorts_only(config, item.get("source_path") or key, item.get("fingerprint")):
            return False
        if item.get("video_type") == "long_form_highlight":
            return True
        if config.get("delta_weekly_only_long_form") is True and not (
                item.get("edit_digest") and (item.get("full_gameplay_export") or {}).get("session_edit")):
            return False
        if item.get("full_session") and not (item.get("edit_digest") and
                (item.get("full_gameplay_export") or {}).get("session_edit")):
            return False
        return archived_match(item)

    weekly = config.get("delta_weekly_highlights", False)
    weekly_close_name = str(config.get("delta_weekly_close_day", "monday")).strip().lower()
    weekly_start_day = WEEKDAYS.get(weekly_close_name, 0)
    save_delta = weekly and config.get("delta_saved_footage") is True
    delta_lead_pad = float(config.get("delta_saved_lead_pad", delta_footage.DEFAULT_LEAD_PAD))
    delta_tail_pad = float(config.get("delta_saved_tail_pad", delta_footage.DEFAULT_TAIL_PAD))
    delta_top_k_archive = max(0, int(config.get("delta_weekly_top_k_archive", delta_footage.DEFAULT_TOP_K_ARCHIVE)))
    delta_top_lead_pad = float(config.get("delta_saved_top_lead_pad", delta_footage.DEFAULT_TOP_LEAD_PAD))
    delta_top_tail_pad = float(config.get("delta_saved_top_tail_pad", delta_footage.DEFAULT_TOP_TAIL_PAD))
    delta_min_fights = max(1, int(config.get("delta_delete_min_fights", 1)))
    footage_root = output_root.resolve() / "Delta-Force" / "Saved Footage"
    archives = meta.get("delta_footage", {}) if save_delta else {}

    def archived_match(row):
        return (save_delta and row.get("video_type") == "gameplay_recording"
                and is_delta(row.get("game")) and row.get("fingerprint") in archives)
    full_privacy = config.get("full_video_privacy", privacy)
    if full_privacy not in {"private", "unlisted", "public"}:
        raise ValueError("Invalid full_video_privacy setting")
    challenge_playlist = config.get("genshin_challenge_playlist", "Genshin Impact")
    long_form_playlist = config.get("long_form_playlist", "Highlights")
    long_form_folders = {f.casefold() for f in config.get("long_form_folders", ["Long Form", "Top 10", "Compilations"])}
    daily_limit = int(config.get("daily_upload_attempt_limit", 100))
    max_recordings = int(config.get("max_recordings_per_run", 2))
    if max_recordings < 0:
        raise ValueError("max_recordings_per_run must be zero or positive")
    from clipsurge import env_config
    max_shorts = env_config.max_shorts_per_day(int(config.get("max_shorts_per_day", 1) or 1))
    daily_shorts = meta.setdefault("shorts_by_date", {})
    shorts_created = shorts_uploaded = full_uploaded = 0
    pacific = ZoneInfo("America/Los_Angeles")
    max_full_per_day = int(config.get("max_full_uploads_per_day", 1) or 1)
    priority_paths = []
    for raw_p in list(config.get("priority_uploads") or []) + list(priority_uploads or []):
        try:
            priority_paths.append(Path(raw_p).resolve())
        except Exception:
            pass
    today_key = time.strftime("%Y-%m-%d")
    excluded_paths, blocked_fps, saved_exclusions, excluded = upload_exclusions(state, config)
    meta["excluded_fingerprints"] = sorted(blocked_fps)
    upload_failed = False

    def upload_slot(quota_day):
        used = int(daily_attempts.get(quota_day, 0))
        if used >= daily_limit:
            print(f"Daily upload attempt limit reached ({used}/{daily_limit}).", flush=True)
            return False
        return True

    if blocked_fps != saved_exclusions:
        save_state(state_file, state)
    attempted_full, attempted_shorts, attempted_metadata = set(), set(), set()
    attempted_links = set()
    publishing_stopped = False

    def hold_publishing(error):
        nonlocal publishing_stopped, upload_failed
        reason = youtube_upload.channel_failure(error)
        if reason is None:
            return False
        hold = {"reason": reason}
        if reason == "reconnect":
            hold["token_version"] = youtube_upload.token_version()
            message = "YouTube authorization expired or was revoked. Run Connect-YouTube.bat to reconnect."
        else:
            now = datetime.now(pacific)
            if reason == "daily-quota":
                publication_gate.hold_quota()
                retry_at = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            else:
                delay = youtube_upload.retry_delay(error, default=86400 if reason == "upload-limit" else 900)
                retry_at = now.timestamp() + delay
            hold["until"] = retry_at
            message = f"YouTube paused publishing ({reason}). Queued uploads will retry after the cooldown."
        meta["youtube_hold"] = hold
        publishing_stopped = upload_failed = True
        save_state(state_file, state)
        print(message, file=sys.stderr, flush=True)
        return True

    def recover_links():
        """Reconcile older Shorts and interrupted callbacks using existing video IDs."""
        nonlocal upload_failed
        pending = [
            (key, row) for key, row in state.items()
            if key != "_meta" and isinstance(row, dict) and row.get("youtube_id")
            and (not row.get("full_youtube_id") or row.get("linked_full_id") != row["full_youtube_id"])
            and row.get("description_link") not in {"review", "unavailable"}
        ]
        # A permanently unavailable Short must not starve the rest of the queue.
        pending.sort(key=lambda entry: entry[1].get("link_last_attempt", 0))
        for key, short in pending:
            if len(attempted_links) >= 10:
                break
            if excluded(key, short):
                continue
            parent = state.get(short.get("recording_key"), {})
            full_id = short.get("full_youtube_id")
            if not full_id and parent.get("version") == short.get("version"):
                full_id = parent.get("full_youtube_id")
            if not full_id:
                continue
            pair = (short["youtube_id"], full_id)
            if short.get("linked_full_id") == full_id or pair in attempted_links:
                continue
            attempted_links.add(pair)
            short["link_last_attempt"] = time.time()
            short["full_youtube_id"] = full_id
            short["status"] = "fully_uploaded"
            short["description_link"] = "pending"
            try:
                linked = youtube_upload.link_full_video_in_short(*pair)
            except Exception as exc:
                short["link_error"] = type(exc).__name__
                if isinstance(exc, youtube_upload.DescriptionTooLong):
                    short["description_link"] = "review"
                if hold_publishing(exc):
                    return
            else:
                if linked:
                    short.pop("link_misses", None)
                    short["linked_full_id"] = full_id
                    short["description_link"] = "linked"
                    short.pop("link_error", None)
                    short.pop("link_last_attempt", None)
                else:
                    short["link_error"] = "Short unavailable"
                    short["link_misses"] = short.get("link_misses", 0) + 1
                    if short["link_misses"] >= 3:
                        short["description_link"] = "unavailable"
            save_state(state_file, state)
            if short["description_link"] != "linked":
                if short.get("link_error") != "Short unavailable":
                    upload_failed = True
                print(f"Short {pair[0]} description {short['description_link']}: {short['link_error']}",
                      file=sys.stderr, flush=True)
            else:
                print(f"Set Related video in Studio: https://studio.youtube.com/video/{pair[0]}/edit "
                      f"(source video ID: {full_id})", flush=True)

    channel_videos = None
    checked_at = 0

    def publish():
        nonlocal channel_videos, checked_at
        nonlocal publishing_stopped, upload_failed, shorts_uploaded, full_uploaded
        if not allow_upload or publishing_stopped or publication_gate.quota_held():
            return
        hold = meta.get("youtube_hold")
        if hold:
            if hold["reason"] == "reconnect":
                waiting = hold.get("token_version") == youtube_upload.token_version()
            else:
                waiting = time.time() < hold["until"]
            if waiting:
                publishing_stopped = True
                return
            meta.pop("youtube_hold")
            save_state(state_file, state)
        if not youtube_upload.ready():
            credentials_needed = any(
                key != "_meta" and isinstance(item, dict) and not excluded(key, item)
                and (item.get("status") == "awaiting-upload"
                     or item.get("short_session") or item.get("full_metadata_pending")
                     or item.get("description_link") == "pending"
                     or (full_allowed(key, item) and not item.get("full_youtube_id") and not item.get("recording_key")
                         and item.get("full_upload_attempt") in (None, "started", "retry")
                         and (item.get("status") in {"long_form_pending", "challenge-full-pending"}
                              or item.get("youtube_id") or item.get("full_session"))))
                for key, item in state.items()
            )
            if credentials_needed:
                publishing_stopped = upload_failed = True
                print("YouTube authorization is missing. Run the authorization command to reconnect.", file=sys.stderr, flush=True)
            return

        try:
            if channel_videos is None or time.monotonic() - checked_at > 300:
                channel_videos = read_channel_uploads()
                checked_at = time.monotonic()
            if channel_uploads.reconcile(channel_videos, state, youtube_upload.reel_metadata, media_info, excluded):
                save_state(state_file, state)
        except Exception as exc:
            publishing_stopped = upload_failed = True
            print(f"Channel duplicate check failed ({type(exc).__name__}). Uploads paused.", file=sys.stderr, flush=True)
            return

        # Publish eligible Shorts before starting long transfers (priority paths first).
        short_items = sorted(
            state.items(),
            key=lambda kv: (bool(isinstance(kv[1], dict) and kv[1].get("experiment")),
                            _is_priority(kv[0], kv[1], priority_paths)),
        )
        for key, item in short_items:
            if key == "_meta" or key in attempted_shorts or not isinstance(item, dict):
                continue
            if item.get("video_type") == "long_form_highlight" or item.get("youtube_id"):
                continue
            if item.get("not_before_date", "") > today_key:
                continue
            reel = item.get("reel")
            if not reel or item.get("short_profile") != content_modes.PROFILE:
                continue
            if not Path(reel).is_file():
                if item.get("status") == "awaiting-upload":
                    item["status"] = "missing-render"
                    save_state(state_file, state)
                continue
            if item.get("status") == "missing-render" and item.get("reel_fingerprint"):
                item["status"] = "awaiting-upload"
                save_state(state_file, state)
            if (Path(reel).resolve().is_relative_to(footage_root)
                    or item.get("source_path") and Path(reel).resolve() == Path(item["source_path"]).resolve()
                    or Path(reel).resolve().is_relative_to(input_root.resolve())):
                continue
            resumable = item.get("status") == "upload-started" and item.get("short_session")
            if excluded(key, item) or (item.get("status") != "awaiting-upload" and not resumable):
                continue
            if game_presets.low_hit_title(youtube_upload.reel_metadata(reel).get("title")):
                item["status"] = "rejected-low-damage"
                save_state(state_file, state)
                continue
            parent = state.get(item.get("recording_key"), {})
            if parent.get("version") == item.get("version") and parent.get("full_youtube_id"):
                item["full_youtube_id"] = parent["full_youtube_id"]
            if item.get("require_full_link") and not item.get("full_youtube_id"):
                continue
            upload_date = publication_gate.today()
            short_count = int(daily_shorts.get(upload_date, 0))
            if item.get("experiment") and experiment_days.get(upload_date, 0) >= 2:
                continue
            if short_count >= max_shorts or not publication_gate.available("nightly",state_file.parent):
                print("Daily Shorts limit reached.", flush=True)
                break
            quota_day = datetime.now(pacific).date().isoformat()
            if not item.get("short_session") and not upload_slot(quota_day):
                break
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
            if not publication_gate.transfer_allowed(Path(reel)):
                continue
            item["reel_fingerprint"] = actual_fingerprint
            if not item.get("short_session"):
                daily_attempts[quota_day] = int(daily_attempts.get(quota_day, 0)) + 1
            attempted_shorts.add(key)
            item["status"] = "upload-started"
            save_state(state_file, state)
            resumable_session = bool(item.get("short_session"))
            def save_short_session(uri):
                item["short_session"] = uri
                save_state(state_file, state)

            try:
                title = youtube_upload.public_title(reel, item.get("game") or "Gaming",
                                                    youtube_upload.reel_metadata(reel))
                print(f"Uploading Short: {title}", flush=True)
                video_id = youtube_upload.upload(
                    Path(reel), item.get("game") or "Gaming", privacy,
                    full_video_id=item.get("full_youtube_id"),
                    session_uri=item.get("short_session"), save_session=save_short_session,
                    state_dir=state_file.parent,
                )
            except Exception as exc:
                upload_failed = True
                outcome = youtube_upload.upload_failure(exc, bool(item.get("short_session")))
                item["status"] = {"retry": "awaiting-upload", "review": "upload-needs-review",
                                  "invalid": "upload-invalid"}[outcome]
                item["upload_error"] = type(exc).__name__
                save_state(state_file, state)
                if hold_publishing(exc):
                    return
                print(f"YouTube Short upload failed ({type(exc).__name__}); state: {item['status']}", file=sys.stderr, flush=True)
                continue
            item["youtube_id"] = video_id
            channel_uploads.mark_sent(state, Path(reel), video_id, "short")
            item["uploaded_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if item.get("full_youtube_id"):
                # A resumed session may have started before its full ID was known.
                if resumable_session:
                    item["description_link"] = "pending"
                else:
                    item["linked_full_id"] = item["full_youtube_id"]
                    item["description_link"] = "linked"
            item.pop("short_session", None)
            item.pop("upload_error", None)
            daily_shorts[upload_date] = short_count + 1
            if item.get("experiment"):
                experiment_days[upload_date] = experiment_days.get(upload_date, 0) + 1
            item["status"] = ("fully_uploaded" if (item.get("full_youtube_id") or
                              not full_allowed(item.get("recording_key") or key, parent or item)
                              or item.get("daily_delta_short") or parent.get("full_upload_attempt") == "skip")
                              else "short_only (full_pending)")
            save_state(state_file, state)
            try:
                sidecar = Path(reel).parent / "source.json"
                if sidecar.is_file():
                    data = json.loads(sidecar.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        data.update(youtube_id=video_id, uploaded_at=item["uploaded_at"])
                        analytics_feedback.write_json(sidecar, data)
            except (OSError, ValueError):
                print("Short upload recorded in the ledger. Could not update source.json.", file=sys.stderr, flush=True)
            shorts_uploaded += 1
            print(f"Uploaded Short ({privacy}): {title} | https://www.youtube.com/shorts/{video_id}", flush=True)
            if item.get("full_youtube_id"):
                print(
                    f"Set Related video in Studio: https://studio.youtube.com/video/{video_id}/edit "
                    f"(source video ID: {item['full_youtube_id']})",
                    flush=True,
                )

        # Full recordings have their own limit. Link their Shorts afterward.
        if upload_full:
            pending_long = [
                (k, it) for k, it in state.items()
                if k != "_meta" and isinstance(it, dict) and not it.get("full_youtube_id") and not it.get("recording_key")
                and full_allowed(k, it)
                and not excluded(k, it)
                and (it.get("full_upload_attempt") in (None, "retry") or
                     (it.get("full_upload_attempt") == "started" and it.get("full_session")))
            ]
            # Prioritize manual priority paths first, then recordings with derived Shorts, then standalone highlights.
            pending_long.sort(key=lambda kv: (
                kv[1].get("publish_at") or "9999",
                0 if (kv[1].get("full_gameplay_export") or {}).get("session_edit") else 1,
                _is_priority(kv[0], kv[1], priority_paths),
                kv[1].get("date") or "",
            ))
            for key, item in pending_long:
                if key in attempted_full or item.get("full_upload_attempt") == "already-uploaded":
                    continue
                upload_date = long_form_slots.today().isoformat()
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
                release = item.get("publish_at")
                if "publish_at" in item:
                    try:
                        if not release or not is_highlight or full_privacy != "public":
                            raise ValueError("Invalid schedule or privacy")
                        youtube_upload.full_video_status(full_privacy, release)
                    except (ValueError, TypeError) as exc:
                        print(f"Holding scheduled upload {src_path.name}: {exc}", flush=True)
                        continue
                game = item.get("game") or src_path.parent.name
                attempted_full.add(key)
                try:
                    if is_highlight:
                        upload_source = src_path.resolve()
                        if item.get("full_session") and not item.get("edit_digest"):
                            continue
                        if not upload_source.is_relative_to(output_root.resolve() / basename(game) / "Long Videos"):
                            print(f"Holding unverified long-form input: {src_path.name}", flush=True)
                            continue
                        if not json.loads((upload_source.parent / "source.json").read_text("utf-8")).get("cuts"):
                            continue
                    else:
                        if not archived_match(item):
                            continue
                        archive = archives[item["fingerprint"]]
                        if archive["version"] != [stat.st_size, stat.st_mtime_ns] or Path(archive["source"]) != src_path:
                            continue
                        prepared = item.get("full_gameplay_export") or {}
                        if prepared.get("session_edit"):
                            upload_source = Path(prepared["path"]).resolve()
                            if (prepared["version"] != archive["version"]
                                    or not upload_source.is_relative_to(output_root.resolve() / "Delta-Force" / "Long Videos")
                                    or file_fingerprint(upload_source) != prepared["fingerprint"]):
                                raise ValueError("Prepared edit changed")
                        else:
                            if archive.get("released"):
                                info = media_info(src_path)
                                entry = dict(hits=item.get("weekly_hits", []), duration=float(info["format"]["duration"]),
                                             audio=any(st["codec_type"] == "audio" for st in info["streams"]))
                            else:
                                entry = delta_footage.open_archive(footage_root, archive)
                            dest = (output_root / "Delta-Force" / "Long Videos" / today_key /
                                    item["fingerprint"].split(":")[1] / "Battle-Highlights.mp4").resolve()
                            with media_worker():
                                upload_source = delta_pair.session_edit(src_path, entry, dest, media_info)
                            if upload_source is None:
                                print(f"Insufficient distinct fights for ten minutes: {src_path.name}", flush=True)
                                continue
                            item["full_gameplay_export"] = dict(session_edit=True, path=str(upload_source),
                                version=archive["version"], fingerprint=file_fingerprint(upload_source))
                    if (upload_source.is_relative_to(input_root.resolve())
                            or not valid_edit(upload_source, allow_any_length=bool(item.get("delta_week") or release))
                            or not is_highlight and upload_source.samefile(src_path)):
                        print(f"Holding ineligible long edit: {upload_source.name}", flush=True)
                        continue
                    digest = reel_digest(upload_source)
                    if item.get("edit_digest", digest) != digest:
                        raise ValueError("Edited video changed")
                    item["edit_digest"] = digest
                    save_state(state_file, state)
                except Exception as exc:
                    print(f"Holding long edit: {exc}", flush=True)
                    upload_failed = True
                    continue
                pl_name = youtube_upload.gameplay_playlist(game, long_form_playlist)
                meta_json = youtube_upload.reel_metadata(upload_source)
                if release:
                    schedule = json.loads((upload_source.parent / "source.json").read_text("utf-8"))
                    if schedule.get("publish_at") != release:
                        print(f"Holding inconsistent release date: {upload_source.name}", flush=True)
                        continue
                    pl_name = item.get("scheduled_playlist") or pl_name
                full_title = meta_json.get("full_title") or upload_source.stem
                # A session edit may have been rendered after the initial queue check.
                try:
                    match = channel_uploads.match(channel_videos, upload_source, full_title, media_info)
                except Exception as exc:
                    publishing_stopped = upload_failed = True
                    print(f"Long video duplicate check failed ({type(exc).__name__}). Uploads paused.", flush=True)
                    return
                if match:
                    channel_uploads.record(item, "full", upload_source, match)
                    save_state(state_file, state)
                    continue
                thumb_timestamp = meta_json.get("full_thumbnail_timestamp", meta_json.get("start"))
                if not publication_gate.transfer_allowed(upload_source):
                    continue
                work_dir = upload_source.parent
                if not item.get("full_session"):
                    quota_day = datetime.now(pacific).date().isoformat()
                    if not upload_slot(quota_day):
                        break
                if config.get("split_long_form") and not long_form_slots.claim(
                        state_file.parent, upload_source, channel_videos, release, previous_uploads=used_full):
                    print("Long-form upload or release day occupied. Keeping the edit queued.", flush=True)
                    continue
                if not item.get("full_session"):
                    daily_attempts[quota_day] = int(daily_attempts.get(quota_day, 0)) + 1
                attempted_full.add(key)
                item["full_upload_attempt"] = "started"
                if archived_match(item):
                    item["full_upload_bytes"] = upload_source.stat().st_size
                save_state(state_file, state)

                def record_full_id(video_id):
                    item["full_youtube_id"] = video_id
                    item["full_uploaded_at"] = datetime.now(timezone.utc).isoformat()
                    channel_uploads.mark_sent(state, upload_source, video_id, "full")
                    item["full_metadata_pending"] = {
                        "thumbnail": {"title": full_title, "timestamp": thumb_timestamp,
                                      "game": game, "work_dir": str(work_dir)},
                    }
                    if pl_name:
                        item["full_metadata_pending"]["playlist"] = {"playlist_name": pl_name, "privacy": full_privacy}
                    if is_highlight:
                        item["status"] = "long_form_uploaded"
                    else:
                        if not item.get("reel"):
                            item["status"] = "fully_uploaded"
                        for short in state.values():
                            if not isinstance(short, dict):
                                continue
                            if short is not item and (short.get("recording_key") != key
                                                      or short.get("version") != item.get("version")):
                                continue
                            short["full_youtube_id"] = video_id
                            if short.get("youtube_id"):
                                short["status"] = "fully_uploaded"
                                short["description_link"] = "pending"
                    item.pop("full_upload_attempt", None)
                    item.pop("full_session", None)
                    item.pop("upload_error", None)
                    daily_full[upload_date] = used_full + 1
                    save_state(state_file, state)

                def save_full_session(uri):
                    item["full_session"] = uri
                    save_state(state_file, state)

                try:
                    print(f"Uploading edited highlights: {full_title}", flush=True)
                    full_id = youtube_upload.upload_full_video(
                        upload_source,
                        game,
                        privacy=full_privacy,
                        publish_at=release,
                        playlist_name=pl_name,
                        title=full_title,
                        description=meta_json.get("full_description"),
                        tags=meta_json.get("tags"),
                        thumb_timestamp=thumb_timestamp,
                        work_dir=work_dir,
                        defer_metadata=True,
                        on_uploaded=record_full_id,
                        session_uri=item.get("full_session"),
                        save_session=save_full_session,
                    )
                    if not item.get("full_youtube_id"):
                        record_full_id(full_id)
                    full_uploaded += 1
                    visibility = f"scheduled for {release}" if release else full_privacy
                    print(f"Uploaded long-form ({visibility}, playlist '{pl_name}'): https://www.youtube.com/watch?v={full_id}", flush=True)
                except Exception as exc:
                    upload_failed = True
                    if not item.get("full_youtube_id"):
                        item["full_upload_attempt"] = youtube_upload.upload_failure(exc, bool(item.get("full_session")))
                        item["upload_error"] = type(exc).__name__
                        save_state(state_file, state)
                    if hold_publishing(exc):
                        return
                    print(f"Long-form upload failed ({type(exc).__name__}); state: {item.get('full_upload_attempt', 'uploaded')}", file=sys.stderr, flush=True)

        recover_links()
        if publishing_stopped:
            return

        # Retry metadata separately from video uploads.
        for key, item in state.items():
            if key == "_meta" or not isinstance(item, dict) or item.get("recording_key") or excluded(key, item):
                continue
            pending = item.get("full_metadata_pending", {})
            video_id = item.get("full_youtube_id")
            if not pending or not video_id:
                continue
            for task in tuple(pending):
                if (key, task) in attempted_metadata:
                    continue
                try:
                    if task == "thumbnail":
                        source = Path(item.get("source_path") or key)
                        prepared = item.get("full_gameplay_export") or {}
                        expected = item.get("fingerprint")
                        if prepared.get("session_edit"):
                            source = Path(prepared["path"])
                            expected = prepared["fingerprint"]
                        cached_thumbnail = Path(pending[task]["work_dir"]) / f"youtube-{video_id}.jpg"
                        if not cached_thumbnail.is_file() and not source.is_file():
                            continue
                        if (not cached_thumbnail.is_file() and expected
                                and file_fingerprint(source) != expected):
                            print(f"Thumbnail held because its source changed: {source.name}", file=sys.stderr, flush=True)
                            continue
                        attempted_metadata.add((key, task))
                        youtube_upload.set_full_thumbnail(video_id, source, **pending[task])
                    elif task == "playlist":
                        attempted_metadata.add((key, task))
                        playlist = pending[task]
                        game = item.get("game") or Path(item.get("source_path") or key).parent.name
                        playlist_name = playlist["playlist_name"]
                        if item.get("challenge_type") not in game_presets.GENSHIN_CHALLENGES:
                            playlist_name = youtube_upload.gameplay_playlist(game, playlist_name)
                        youtube_upload.set_full_playlist(video_id, playlist_name, playlist["privacy"])
                    elif task == "title":
                        attempted_metadata.add((key, task))
                        youtube_upload.set_video_title(video_id, **pending[task])
                        print(f"Updated YouTube title: {pending[task]['title']}", flush=True)
                    else:
                        continue
                except Exception as exc:
                    if hold_publishing(exc):
                        return
                    print(f"YouTube {task} for {video_id} will retry: {type(exc).__name__}", file=sys.stderr, flush=True)
                else:
                    pending.pop(task)
                    if not pending:
                        item.pop("full_metadata_pending", None)
                    save_state(state_file, state)

    def publish_with_teasers():
        publish()
        # A linked teaser may have become eligible during the full upload above.
        if any(isinstance(row, dict) and row.get("require_full_link")
               and row.get("status") == "awaiting-upload"
               and state.get(row.get("recording_key"), {}).get("full_youtube_id")
               and key not in attempted_shorts for key, row in state.items()):
            publish()

    publish_with_teasers()
    if not input_root.is_dir():
        raise FileNotFoundError(input_root)

    known_fps = {
        item["fingerprint"]: item for item in state.values()
        if isinstance(item, dict) and item.get("fingerprint")
        and not (
            item.get("longform_status")
            and not item.get("status")
            and not item.get("video_type")
            and not item.get("reel")
        )
    }
    found = processed = 0
    relocated = False
    failures = meta.setdefault("processing_failures", {})

    def recording_paths():
        if only_video is not None:
            target_video = Path(only_video).resolve()
            if target_video.is_file():
                yield target_video
            return
        # New recordings get first use of the budget. Retry only the same file version.
        due = []
        for directory, folders, names in os.walk(input_root):
            folder = Path(directory)
            if folder == input_root:
                folders[:] = [name for name in folders if name.casefold() not in IGNORE_FOLDERS]
                names = []
            folders.sort(key=str.casefold)
            for name in sorted(names, key=str.casefold):
                source = folder / name
                if source.suffix.casefold() not in VIDEO_TYPES:
                    continue
                failure = failures.get(str(source.absolute()).casefold())
                if failure:
                    try:
                        stat = source.stat()
                    except OSError as exc:
                        print(f"Unable to check {name}: {exc}", file=sys.stderr, flush=True)
                        continue
                    if failure["version"] == [stat.st_size, stat.st_mtime_ns]:
                        if failure["retry_date"] and failure["retry_date"] <= today_key:
                            due.append(source)
                        continue
                if is_delta(source.relative_to(input_root).parts[0]) and re.search(
                        r"(?i)\b(operations?|extraction)\b",str(source.relative_to(input_root)).replace("_"," ")):
                    continue
                yield source
        yield from due

    paths = list(recording_paths())
    cached_hits = {}
    if save_delta and only_video is None:
        try:
            blocked = blocked_fps | {r.get("fingerprint") for r in state.values()
                                     if isinstance(r, dict) and r.get("never_upload") and allow_upload}
            archives = delta_footage.archive_library(sys.modules[__name__], input_root, footage_root,
                state, state_file, minimum_age, excluded_paths, blocked, cached_hits,
                lead_pad=delta_lead_pad, tail_pad=delta_tail_pad,
                top_k=delta_top_k_archive, top_lead_pad=delta_top_lead_pad,
                top_tail_pad=delta_top_tail_pad,
                week_fn=lambda path: delta_week(path, start_day=weekly_start_day))
            for row in known_fps.values():
                if (archived_match(row) and row.get("full_upload_attempt") == "skip"
                        and (row.get("daily_delta_short") or row.get("status") == "experiment-source")
                        and not row.get("never_upload")):
                    row.pop("full_upload_attempt")
            save_state(state_file, state)
        except Exception as exc:
            print(f"Delta Force archive deferred: {exc}", file=sys.stderr, flush=True)
            return 1
    if weekly and only_video is None and (upload_full or not allow_upload):
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        done = meta.setdefault("delta_weeks", {})
        start = config.get("delta_weekly_start") or (week_start_for(today, weekly_start_day) - timedelta(days=7)).isoformat()
        blocked = blocked_fps | {r.get("fingerprint") for r in state.values()
                                 if isinstance(r, dict) and r.get("never_upload") and allow_upload}
        try:
            completed = {k for k,v in done.items() if v != "preview" or not allow_upload}
            unsettled = set()
            weeks = closed_delta_weeks(input_root, today, start, completed, excluded_paths, blocked, minimum_age,
                                       unsettled=unsettled, start_day=weekly_start_day)
            cutoff = week_start_for(today, weekly_start_day).isoformat()
            batch = delta_footage.weekly_sources(weeks, archives, footage_root, cutoff, start, completed,
                                                 excluded_paths, blocked, unsettled)
            while batch:
                week, sources, saved = batch
                target = (output_root / "Delta-Force" / "Long Videos" / today_key / ("week-" + week + "-" + uuid4().hex[:8])).resolve()
                def scan_week(path):
                    if path in cached_hits:
                        return cached_hits[path]
                    prior = known_fps.get(file_fingerprint(path), {})
                    if "weekly_hits" in prior:
                        return prior["weekly_hits"]
                    cached_hits[path] = detect(path, load_feed_templates(ROOT.parent / "AutoHighlights"))
                    return cached_hits[path]
                with media_worker():
                    records = delta_pair.build(sources, target, media_info, scan_week,
                                               file_fingerprint, today_key, allow_upload, week=week, saved=saved,
                                               used_titles=delta_pair.previous_titles(state))
                state.update(records)
                done[week] = "queued" if records and allow_upload else "preview" if records else "insufficient"
                save_state(state_file, state)
                shorts_created += int(bool(records))
                print(f"Delta Force week of {week}: {done[week]}", flush=True)
                if records:
                    break
                # A sparse or legacy week shouldn't hide a newer completed one.
                completed.add(week)
                batch = delta_footage.weekly_sources(weeks, archives, footage_root, cutoff, start,
                                                     completed, excluded_paths, blocked, unsettled)
        except Exception as exc:
            print(f"Weekly Delta Force edit deferred ({type(exc).__name__}): {exc!r}", file=sys.stderr, flush=True)
            upload_failed = True
    if weekly:
        publish_with_teasers()
    if (not weekly and only_video is None and config.get("delta_pair_highlights", False) and (not max_recordings or max_recordings >= 2)
            and (upload_full or not allow_upload)):
        pair = []
        seen = set(known_fps) | blocked_fps
        for source in paths:
            game = source.relative_to(input_root).parts[0]
            if " ".join(re.split(r"[-_\s]+", game.casefold())) != "delta force":
                continue
            try:
                path = source.resolve()
                identity = str(path).casefold()
                if identity in state or identity in excluded_paths or not path.is_file():
                    continue
                if time.time() - path.stat().st_mtime < minimum_age:
                    continue
                fp = file_fingerprint(path)
                if fp not in seen:
                    seen.add(fp)
                    pair.append(path)
            except OSError:
                continue
            if len(pair) == 2:
                break
        if len(pair) == 2:
            target = (output_root / "Delta-Force" / "Long Videos" / today_key / ("pair-" + uuid4().hex)).resolve()
            def scan_pair(path):
                print(f"Scanning Delta Force session: {path.name}", flush=True)
                cached_hits[path] = detect(path, load_feed_templates(ROOT.parent / "AutoHighlights"))
                return cached_hits[path]
            try:
                with media_worker():
                    records = delta_pair.build(pair, target, media_info, scan_pair,
                                               file_fingerprint, today_key, allow_upload,
                                               used_titles=delta_pair.previous_titles(state))
            except MediaWorkerBusy:
                raise
            except Exception as exc:
                print(f"Delta pair unavailable ({exc}). Using per-recording edits.", flush=True)
                records = {}
            if records:
                state.update(records)
                for path in pair:
                    failures.pop(str(path).casefold(), None)
                save_state(state_file, state)
                known_fps.update({r["fingerprint"]: r for r in records.values() if r.get("fingerprint")})
                found = processed = 2
                shorts_created = 1
                print(f"Created a Delta Force highlight and linked Short in {target}", flush=True)

    for source in paths:
        relative = source.relative_to(input_root)
        failure_key = str(source.absolute()).casefold()
        try:
            if not source.is_file():
                continue
            stat = source.stat()
            if minimum_age > 0 and time.time() - stat.st_mtime < minimum_age:
                continue
            identity = str(source.resolve()).casefold()
            if identity in excluded_paths:
                continue
            version = [stat.st_size, stat.st_mtime_ns]
            failure = failures.get(failure_key)
            if failure and failure["version"] != version:
                del failures[failure_key]
                failure = None
                save_state(state_file, state)
            prev = state.get(identity, {})
            if prev.get("version") == version and not (
                    prev.get("longform_status") and not any(prev.get(k) for k in ("status", "video_type", "reel"))):
                continue
            fp = file_fingerprint(source)
        except OSError as exc:
            print(f"Skipping unavailable recording {relative}: {exc}", file=sys.stderr, flush=True)
            continue
        if fp in blocked_fps:
            continue
        if fp in known_fps:
            if failures.pop(failure_key, None):
                save_state(state_file, state)
            prior_recording = known_fps[fp]
            prior_source = prior_recording.get("source_path")
            if prior_source and (not Path(prior_source).is_file() or file_fingerprint(prior_source) != fp):
                relocated = True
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
        if max_recordings and found >= max_recordings:
            print(f"Recording limit reached ({max_recordings} per run).", flush=True)
            break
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
            failures.pop(failure_key, None)
            save_state(state_file, state)
            processed += 1
            print(f"Queued long-form video for Phase 2: {relative}", flush=True)
            continue

        game = top_folder
        mappings = config.get("coop_voice_tracks",{})
        import coop_candidates
        auto_shadowplay = None
        if content_modes.mode_for(game, voice=game in mappings) != content_modes.COOP:
            auto_shadowplay, _ = coop_candidates.detect_shadowplay_tracks(source)
        if content_modes.mode_for(game, voice=(game in mappings) or bool(auto_shadowplay)) == content_modes.COOP:
            found -= 1
            import candidate_state
            target = (state_file.parent/"coop-review"/hashlib.sha256(
                (fp+json.dumps(mappings[game],sort_keys=True)).encode()).hexdigest()[:16]
                if mappings.get(game) else candidate_state.directory_for(state_file.parent, source))
            try:
                from clipsurge import env_config
                use_llm = env_config.head_shorts_editor_llm(config.get("head_shorts_editor_llm") is True)
                saved = target / "candidates.json"
                if not saved.exists() or not mappings.get(game):
                    with media_worker():
                        coop_candidates.stage(source,game,mappings.get(game),target,
                                              use_llm=use_llm, deadline=time.time() + 45*60)
                cand_file = target/"candidates.json"
                if cand_file.is_file():
                    cand_data = json.loads(cand_file.read_text("utf-8"))
                    unit_mode = cand_data.get("version") == 2
                    if unit_mode and (cand_data.get("offline") or cand_data.get("source_key") != candidate_state.source_key(source)):
                        raise ValueError("Refusing mismatched or replayed approval")
                    if cand_data.get("shadowplay_2track") and cand_data.get("candidates"):
                        import hinglish_captions, split_layout, vertical_renderer
                        coop_out = output_root / basename(game) / "Shorts" / today_key / (basename(source.stem)+"-"+uuid4().hex[:8])
                        if unit_mode:
                            coop_out = output_root / basename(game) / "Shorts" / "Review" / cand_data["source_key"]
                        total_dur = float(cand_data.get("source_duration") or 0.0)
                        _, target_ok = coop_candidates.candidate_limits(total_dur)
                        ranked_cands = sorted(
                            enumerate(cand_data["candidates"], 1),
                            key=lambda item: (-float(item[1].get("triage_score", 0)), -float(item[1].get("total_score", item[1].get("score", 0.0))), item[0]),
                        )
                        rendered_for_video = 0
                        for c_idx, pick in ranked_cands:
                            if rendered_for_video >= target_ok:
                                break
                            if unit_mode and (pick.get("decision") != "APPROVE" or pick.get("rendered_sha256")):
                                continue
                            ed = pick.get("editorial") if isinstance(pick.get("editorial"), dict) else {}
                            if ed.get("decision") == "REJECT":
                                print(f"Co-op Short {c_idx} skipped by Head Shorts Editor: {ed.get('reject_reason')}", flush=True)
                                continue
                            if ed.get("status") == "rate_limited" or ed.get("error_kind") == "rate_limited":
                                print(f"Co-op Short {c_idx} skipped (rate-limited/quota exhausted; never fallback-rendered).", flush=True)
                                continue
                            is_outage_fb = bool(ed.get("fallback_used")) and ed.get("error_kind", "outage_5xx") == "outage_5xx"
                            if is_outage_fb and int(pick.get("rank_index", c_idx - 1)) >= target_ok:
                                print(f"Co-op Short {c_idx} skipped (bottom-ranked outage fallback disallowed).", flush=True)
                                continue
                            if use_llm and ed.get("decision") != "APPROVE" and not is_outage_fb:
                                continue
                            plan = pick.get("plan") if isinstance(pick.get("plan"), dict) and pick["plan"].get("pre_rebased") else None
                            if plan:
                                raw_cuts = [dict(rc) for rc in plan["cuts"]]
                                cuts = (
                                    [dict(rc, layout="fullscreen") for rc in raw_cuts]
                                    if game.casefold() == "far cry 5"
                                    else split_layout.expand_cuts_by_layout(raw_cuts)
                                )
                                caps = list(plan.get("captions") or [])
                                hook = hinglish_captions.sanitize_ascii_roman(plan.get("hook") or f"{game} crazy moment")
                                c_dir = coop_out / f"short-{c_idx:02d}"
                                c_dir.mkdir(parents=True, exist_ok=True)
                                final_mp4 = c_dir / f"{c_idx:02d}-{cand_data['source_key']}-{int(pick['peak_sec'])}.mp4"
                                if final_mp4.exists():
                                    # Recover an interruption only if the saved plan and output agree.
                                    side = json.loads((c_dir/"source.json").read_text("utf8"))
                                    if side.get("plan") != plan or side.get("sha256") != reel_digest(final_mp4):
                                        raise ValueError("Existing edit requires review")
                                    dur = vertical_renderer.qa_check_render(final_mp4, content_modes.UNIT_COOP)["duration_sec"]
                                else:
                                    dur = vertical_renderer.render(
                                        cuts, final_mp4, content_modes.UNIT_COOP, hook, caps,
                                        sfx_events=plan.get("sfx_events") or (),
                                        editorial=ed, pre_rebased=True,
                                    )
                            else:
                                s0, e0 = float(pick["start"]), float(pick["end"])
                                raw_segs = ed.get("segments") or [{"start_sec": s0, "end_sec": e0}]
                                raw_cuts = [
                                    {"path": str(source), "start": float(sg["start_sec"]), "end": float(sg["end_sec"]),
                                     "x": 960, "y": 540, "mix": [(0, 0.72), (1, 1.35)]}
                                    for sg in raw_segs
                                ]
                                cuts = (
                                    [dict(rc, layout="fullscreen") for rc in raw_cuts]
                                    if game.casefold() == "far cry 5"
                                    else split_layout.expand_cuts_by_layout(raw_cuts)
                                )
                                cap_source = ed.get("cleaned_captions") or pick.get("turns") or pick.get("mic_segments") or []
                                use_relative_caps = bool(ed.get("cleaned_captions"))
                                caps = []
                                for t in cap_source:
                                    ts0 = float(t.get("start", 0))
                                    te0 = float(t.get("end", 0))
                                    if not use_relative_caps:
                                        ts0 -= s0
                                        te0 -= s0
                                    clean_txt = hinglish_captions.sanitize_ascii_roman(t.get("text", ""))
                                    if clean_txt and te0 - ts0 >= 0.35:
                                        caps.append([round(max(0.0, ts0), 2), round(min(e0 - s0, te0), 2), 0, clean_txt])
                                raw_hook = (ed.get("top_hook_text") or ed.get("youtube_title") or "").strip()
                                if not raw_hook or raw_hook.lower().strip("!?., ") in {"bhai yeh kya scene hai", "bhai ye kya scene hai"}:
                                    raw_hook = f"{game} crazy moment"
                                hook = hinglish_captions.sanitize_ascii_roman(raw_hook)
                                c_dir = coop_out / f"short-{c_idx:02d}"
                                c_dir.mkdir(parents=True, exist_ok=True)
                                final_mp4 = c_dir / "gameplay-reel.mp4"
                                dur = vertical_renderer.render(
                                    cuts, final_mp4, content_modes.COOP, hook, caps,
                                    sfx_events=ed.get("sfx_events") or (),
                                    transition_events=ed.get("transition_events") or (),
                                    editorial=ed if ed.get("decision") == "APPROVE" else None,
                                )
                            (c_dir / "source.json").write_text(json.dumps({
                                "source": str(source), "game": game, "mode": "coop_hindi",
                                "title": (plan.get("youtube_title") if plan else None) or ed.get("youtube_title") or hook,
                                "description": (plan.get("youtube_description") if plan else None) or ed.get("youtube_description") or "",
                                "length": dur, "editorial": ed,
                                **({"plan": plan, "sha256": reel_digest(final_mp4),
                                    "triage_score": pick["triage_score"], "created_at": pick["created_at"]}
                                   if plan else {}),
                            }, ensure_ascii=False, indent=2), encoding="utf-8")
                            shorts_created += 1
                            if unit_mode:
                                pick.update(rendered_path=str(final_mp4.resolve()), rendered_sha256=reel_digest(final_mp4))
                                candidate_state.checkpoint(target, cand_data)
                            rendered_for_video += 1
                            print(f"Created co-op Short {c_idx} from {relative}: {final_mp4.name} ({dur:.1f}s)", flush=True)
            except Exception as exc:
                print(f"Co-op source held for review ({type(exc).__name__}: {exc}).",flush=True)
            continue
        target = output_root / basename(game) / "Shorts" / today_key / (basename(source.stem)+"-"+uuid4().hex[:8])
        try:
            print(f"Creating Shorts from {relative}", flush=True)
            prior = next((item.get("preset") for item in reversed(list(state.values()))
                          if isinstance(item, dict) and item.get("game") == game and item.get("preset")),None)
            with media_worker():
                check_render_space(target)
                options = {"upcoming_materials": upcoming_materials} if upcoming_materials else {}
                if weekly and is_delta(game) and source.resolve() not in cached_hits:
                    cached_hits[source.resolve()] = detect(source, load_feed_templates(ROOT.parent / "AutoHighlights"))
                if source.resolve() in cached_hits:
                    options["delta_hits"] = cached_hits[source.resolve()]
                if " ".join(re.split(r"[-_\s]+", game.casefold())) == "genshin impact":
                    options.update(abyss_opening_index=next_opening, preferred_abyss_opening=preferred_abyss_opening)
                result, rendered = run_recording(source, game, target, prior, **options)
            reels = rendered if isinstance(rendered, list) else ([rendered] if rendered else [])
            reel = reels[0] if reels else None
            metadata = youtube_upload.reel_metadata(reel)
            record = {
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
            if weekly and is_delta(game) and not archived_match(record):
                record.update(full_upload_attempt="skip", daily_delta_short=True)
            manifest = target / "recording.json"
            if manifest.is_file():
                challenge_metadata = json.loads(manifest.read_text(encoding="utf-8"))
                record.update(
                    challenge_type=challenge_metadata["challenge_type"],
                    challenge_metadata=challenge_metadata, full_playlist=challenge_playlist,
                    preset=challenge_metadata["challenge_type"],
                )
            prior_lf = state.get(identity) if isinstance(state.get(identity), dict) else {}
            for _lf_key in ("longform_status", "held_since", "longform_watchability", "promoted_at"):
                if _lf_key in prior_lf and _lf_key not in record:
                    record[_lf_key] = prior_lf[_lf_key]
            records = {identity: record}
            for index, extra in enumerate(reels[1:], start=2):
                records[f"{identity}#{target.name}-{index}"] = {
                    **record, "reel": extra, "recording_key": identity,
                    "fingerprint": None,
                    "reel_fingerprint": reel_digest(extra),
                }
            for item in records.values():
                cut = youtube_upload.reel_metadata(item["reel"])
                if item["reel"]:
                    item["short_profile"] = content_modes.PROFILE
                item.update({field: cut.get(field) for field in analytics_feedback.CUT_FIELDS})
            if weekly and is_delta(game):
                record["weekly_hits"] = cached_hits[source.resolve()]
        except Exception as exc:
            if (isinstance(exc, OSError) and exc.errno == errno.ENOSPC) or isinstance(exc, MediaWorkerBusy):
                print(f"Processing paused: {exc}", file=sys.stderr, flush=True)
                break
            attempts = failure["attempts"] + 1 if failure else 1
            retry_date = None
            if attempts < 3:
                delay = 1 if attempts == 1 else 3
                retry_date = (date.fromisoformat(today_key) + timedelta(days=delay)).isoformat()
            failures[failure_key] = {
                "source_path": str(source.absolute()), "version": version, "game": game,
                "date": today_key, "attempts": attempts, "retry_date": retry_date,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
            save_state(state_file, state)
            action = f"retry on {retry_date}" if retry_date else "needs manual review"
            print(f"{relative}: failed {attempts} time(s), {action}: {exc}", file=sys.stderr, flush=True)
            continue
        failures.pop(failure_key, None)
        state.update(records)
        if allow_upload:
            next_opening += sum(item.get("opening_experiment") is True for item in records.values())
            if next_opening:
                meta["abyss_openings_assigned"] = next_opening
        known_fps[fp] = record
        save_state(state_file, state)
        processed += 1
        shorts_created += len(reels)
        print(f"Created {len(reels)} Short(s) from {relative}.", flush=True)

    if processed or relocated:
        publish_with_teasers()

    if save_delta and allow_upload:
        try:
            needed = delta_footage.pending_edits(sys.modules[__name__], state, state_file.parent, trial_enabled)
            if needed is not None:
                templates = None

                def verify_feed(clip):
                    nonlocal templates
                    if templates is None:
                        templates = load_feed_templates(ROOT.parent / "AutoHighlights")
                    # Trimming can shift the sampling grid past a fast-moving feed row.
                    return detect(clip, templates) or detect(clip, templates, fps=8)

                with media_worker():
                    delta_footage.cleanup_after_scan(
                        sys.modules[__name__], input_root, footage_root, state, state_file,
                        needed, excluded_paths, blocked_fps,
                        lambda path, fp: not shorts_only(config, path, fp),
                        lead_pad=delta_lead_pad, tail_pad=delta_tail_pad,
                        top_k=delta_top_k_archive, top_lead_pad=delta_top_lead_pad,
                        top_tail_pad=delta_top_tail_pad,
                        min_fights=delta_min_fights,
                        verify_only=True,
                        detect_fn=verify_feed,
                    )
            else:
                print("Delta Force post-scan cleanup deferred: retention plan missing.", flush=True)
        except Exception as exc:
            print(f"Delta Force post-scan cleanup deferred: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            upload_failed = True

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
    print(f"Run totals: {shorts_created} Shorts created, {shorts_uploaded} Shorts uploaded, "
          f"{full_uploaded} long-form videos uploaded.", flush=True)
    if upload_failed or processed < found:
        return 1
    return 0


def promote_held_recording(state_file: Path, target: str) -> str:
    """Override a HOLD recording in the ledger back to PUBLISH within the grace window."""
    state = load_state(state_file)
    raw_target = str(target or "").strip()
    if not raw_target:
        raise ValueError("Empty --promote-held target")
    target_cf = raw_target.casefold()
    try:
        target_res = str(Path(raw_target).resolve()).casefold()
    except OSError:
        target_res = target_cf
    matched_key = None
    matched_row = None
    for key, row in state.items():
        if key == "_meta" or not isinstance(row, dict):
            continue
        if str(row.get("longform_status") or "").upper() != "HOLD":
            continue
        sp = str(row.get("source_path") or "")
        sp_p = Path(sp) if sp else None
        if (
            (sp and sp.casefold() in {target_cf, target_res})
            or (sp_p is not None and sp_p.name.casefold() == target_cf)
            or (sp_p is not None and sp_p.stem.casefold() == target_cf)
            or key.casefold() == target_cf
        ):
            matched_key = key
            matched_row = row
            break
    if matched_row is None:
        raise ValueError(f"No HOLD recording matches '{raw_target}'")
    matched_row["longform_status"] = "PUBLISH"
    matched_row.pop("held_since", None)
    matched_row["promoted_at"] = datetime.now(timezone.utc).isoformat()
    save_state(state_file, state)
    label = Path(matched_row.get("source_path") or matched_key).name
    print(f"[longform] Promoted HOLD -> PUBLISH: {label}", flush=True)
    return matched_key


def cleanup_storage(args):
    import storage_cleanup
    import youtube_upload
    try:
        state_file = args.state / LEDGER_FILENAME
        config = json.loads((ROOT/"config.json").read_text(encoding="utf-8-sig"))
        from contextlib import nullcontext
        with (nullcontext(None) if args.local_only else youtube_upload._client()) as api:
            storage_cleanup.run_storage_cleanup(
                load_state(state_file), api, app=sys.modules[__name__], config=config,
                state_file=state_file, input_root=args.input.absolute(), output_root=args.output,
                local_only=args.local_only, dry_run=args.cleanup_dry_run)
        return 0
    except Exception as exc:
        print(f"[cleanup] Deferred ({type(exc).__name__}). Check upload verification and local files.", file=sys.stderr)
        return 1


def main():

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,default=Path(r"E:\Gaming Videos"))
    parser.add_argument("--video",type=Path,default=None,
                        help="Process only this single video file (infers game name from its parent folder)")
    parser.add_argument("--output",type=Path,default=ROOT.parent/"exports")
    parser.add_argument("--state",type=Path,default=ROOT/"state")
    parser.add_argument("--minimum-age",type=int,default=MIN_AGE_SECONDS)
    parser.add_argument("--priority", action="append", default=[],
                        help="File or folder path to upload before all other queued videos")
    cleanup_modes = parser.add_mutually_exclusive_group()
    cleanup_modes.add_argument("--cleanup-dry-run", action="store_true", help="Verify and list cleanup candidates only")
    cleanup_modes.add_argument("--cleanup-only", action="store_true", help="Run storage cleanup after nightly workers")
    cleanup_modes.add_argument("--no-cleanup", action="store_true", help="Skip storage cleanup for this run")
    parser.add_argument("--local-only", action="store_true",
                        help="Keep new recordings and reels out of the automatic upload queue")
    parser.add_argument("--replay-triage", type=Path,
                        help="Replay saved scores by recording and peak, offline only")
    parser.add_argument("--dump-moments", action="store_true",
                        help="Print discovered moment table (local_score, channels, triage) for threshold calibration")
    parser.add_argument("--longform-dry-run", action="store_true",
                        help="Evaluate long-form condenser (keep/cut, split points, PUBLISH/HOLD) without rendering, uploading, or deleting")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--promote-held", type=str, default=None,
                         help="Override a HOLD long-form recording back to PUBLISH in the state ledger")
    actions.add_argument("--retry-recording", type=Path,
                         help="Clear the failure hold on a reviewed recording for the next scan")
    actions.add_argument("--approve-reel", type=Path,
                        help="Queue a specific review-only reel for the next scheduled run")
    actions.add_argument("--sync-queue", action="store_true",
                         help="Check channel uploads and refresh the queue without publishing")
    actions.add_argument("--refresh-queue", action="store_true",
                         help="Refresh the dated Queued Videos folder without uploading")
    args = parser.parse_args()
    if (args.sync_queue or args.refresh_queue) and args.priority:
        parser.error("Queue checks cannot be combined with --priority")
    if args.video is not None and not args.video.is_file():
        parser.error(f"Video file not found: {args.video}")
    if args.video is not None and args.priority:
        parser.error("--video cannot be combined with --priority")
    if args.local_only and args.priority:
        parser.error("--priority uploads immediately and cannot be used with --local-only")
    if args.replay_triage and not (args.local_only and args.video and args.dump_moments):
        parser.error("Replay requires --local-only --video FILE --dump-moments")
    if args.local_only:
        if any((args.refresh_queue, args.sync_queue,
                args.approve_reel, args.retry_recording, args.promote_held)):
            parser.error("Local analysis cannot modify the publishing queue or run cleanup")
        if args.cleanup_only or args.cleanup_dry_run:
            return cleanup_storage(args)
        if args.state == ROOT / "state":
            args.state = ROOT.parent / "data" / "offline" / "state"
        if args.output == ROOT.parent / "exports":
            args.output = ROOT.parent / "data" / "offline" / "exports"
        switches = dict(CLIPSURGE_OFFLINE="1", HF_HUB_OFFLINE="1", HEAD_SHORTS_EDITOR_LLM="false")
        original = {k: os.environ.get(k) for k in switches}
        try:
            os.environ.update(switches)
            return _run_args(args, parser)
        finally:
            for key, value in original.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    return _run_args(args, parser)


def _run_args(args, parser):
    import msvcrt
    args.state.mkdir(parents=True,exist_ok=True)
    with (args.state/"run.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print("Another gameplay scan is already running.")
            return 0
        if args.cleanup_dry_run or args.cleanup_only:
            return cleanup_storage(args)
        if args.sync_queue:
            sync_channel_queue(args.output, args.state)
            return 0
        if args.refresh_queue:
            refresh_queue(args.output, args.state)
            return 0
        if args.promote_held:
            try:
                promote_held_recording(args.state / LEDGER_FILENAME, args.promote_held)
                return 0
            except ValueError as exc:
                parser.error(str(exc))
        if args.retry_recording:
            state_file = args.state / LEDGER_FILENAME
            state = load_state(state_file)
            failures = state.get("_meta", {}).get("processing_failures", {})
            key = str(args.retry_recording.absolute()).casefold()
            if failures.pop(key, None) is None:
                parser.error("No processing failure matches that recording")
            save_state(state_file, state)
            print("Failure hold cleared for the next scan.")
            return 0
        if args.approve_reel:
            if args.local_only:
                parser.error("--approve-reel cannot be combined with --local-only")
            state_file = args.state / LEDGER_FILENAME
            state = load_state(state_file)
            for item in state.values():
                if (isinstance(item, dict) and item.get("reel")
                        and Path(item["reel"]).resolve() == args.approve_reel.resolve()
                        and item.get("status") == "highlight-needs-review"
                        and not item.get("never_upload")):
                    item["status"] = "awaiting-upload"
                    save_state(state_file, state)
                    try_refresh_queue(args.output, args.state)
                    return 0
            parser.error("No eligible review-only reel matches that path")
        if args.priority:
            try:
                return upload_priority_now(args.priority, args.state)
            finally:
                try_refresh_queue(args.output, args.state)
        if args.video is not None:
            only_video = args.video.resolve()
            input_root = only_video.parent.parent if only_video.parent != only_video.parent.parent else only_video.parent
            data = None
            if args.dump_moments or args.longform_dry_run:
                if args.dump_moments:
                    import coop_candidates, moment_discovery
                    target = args.state / "coop-review" / only_video.stem
                    sp_tracks, sp_stream = coop_candidates.detect_shadowplay_tracks(only_video)
                    use_llm = False
                    try:
                        from clipsurge import env_config
                        use_llm = env_config.head_shorts_editor_llm(False)
                    except Exception:
                        pass
                    if args.local_only:
                        import candidate_state
                        replay = None
                        tag = "evidence"
                        if args.replay_triage:
                            archive = args.replay_triage.read_bytes()
                            historical = json.loads(archive)
                            if Path(historical["source"]).resolve() != only_video:
                                parser.error("Replay belongs to a different recording")
                            replay = {}
                            for c in historical["candidates"]:
                                pk = c["peak_sec"]
                                if pk in replay:
                                    parser.error("Duplicate peak in replay")
                                replay[pk] = dict(score=c.get("triage_score"), event=c.get("event"),
                                    payoff_present=c.get("payoff_present"), what_happens=c.get("what_happens"))
                            tag = "replay-" + hashlib.sha256(archive).hexdigest()[:12]
                        print(f"[offline] {tag} — no remote inference or publishing", flush=True)
                        target = candidate_state.directory_for(args.state / tag, only_video)
                        data = candidate_state.run(only_video, only_video.parent.name, target,
                            intake=sp_stream, use_llm=False, evaluate=None, offline=True,
                            replay=replay, asr_dir=args.state, review_dir=args.state)
                        print(target / "candidates.json", data["evaluation_summary"], flush=True)
                    else:
                        import candidate_state
                        target = candidate_state.directory_for(args.state, only_video)
                        data = coop_candidates.stage_shadowplay_candidates(
                            only_video, only_video.parent.name, target,
                            intake_stream=sp_stream, use_llm=use_llm,
                        )
                    print(moment_discovery.format_moments_table(data.get("candidates") or []), flush=True)
                if args.longform_dry_run:
                    import episode_splitter
                    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
                    episode_splitter.produce_condensed(
                        only_video, only_video.parent.name, args.output / "longform_episodes", config,
                        state=load_state(args.state / LEDGER_FILENAME), dry_run=True, candidate_data=data,
                    )
                return 0
            return run_nightly(input_root, args.output, args.state, 0, not args.local_only,
                               priority_uploads=args.priority, only_video=only_video)
        if args.longform_dry_run:
            import episode_splitter
            config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
            st = load_state(args.state / LEDGER_FILENAME)
            for vid, game, _fp in episode_splitter.discover(args.input.absolute(), config, st):
                episode_splitter.produce_condensed(
                    vid, game, args.output / "longform_episodes", config, state=st, dry_run=True,
                )
            return 0
        result = run_nightly(args.input,args.output,args.state,args.minimum_age,not args.local_only, priority_uploads=args.priority)
        if not args.local_only and not args.no_cleanup:
            result = cleanup_storage(args) or result
        return result


if __name__ == "__main__":
    raise SystemExit(main())
