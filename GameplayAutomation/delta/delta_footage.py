"""Save reusable full-frame Delta Force fights before retiring a recording."""
import hashlib
import json
import subprocess
import time as _time
from pathlib import Path
from tempfile import TemporaryDirectory

from analytics_feedback import write_json
from clipsurge.workload import check_render_space, encode_video
from game_presets import delta_force_fights


DEFAULT_LEAD_PAD = 7.0
DEFAULT_TAIL_PAD = 5.0
DEFAULT_TOP_LEAD_PAD = 15.0
DEFAULT_TOP_TAIL_PAD = 10.0
DEFAULT_TOP_K_ARCHIVE = 12


def clip_padding(rank, *, lead_pad=DEFAULT_LEAD_PAD, tail_pad=DEFAULT_TAIL_PAD,
                 top_k=DEFAULT_TOP_K_ARCHIVE, top_lead_pad=DEFAULT_TOP_LEAD_PAD,
                 top_tail_pad=DEFAULT_TOP_TAIL_PAD):
    """Return pre-planned (lead, tail) padding: wide ~60s window for top-ranked fights, compact for the rest."""
    if int(top_k) > 0 and int(rank) <= int(top_k):
        return max(float(lead_pad), float(top_lead_pad)), max(float(tail_pad), float(top_tail_pad))
    return max(0.0, float(lead_pad)), max(0.0, float(tail_pad))


def stamp(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save_fights(source, fp, week, hits, root, info, *,
                lead_pad=DEFAULT_LEAD_PAD, tail_pad=DEFAULT_TAIL_PAD,
                top_k=DEFAULT_TOP_K_ARCHIVE, top_lead_pad=DEFAULT_TOP_LEAD_PAD,
                top_tail_pad=DEFAULT_TOP_TAIL_PAD):
    """Publish a manifest only when the entire recording has been archived."""
    lead_pad = max(0.0, float(lead_pad))
    tail_pad = max(0.0, float(tail_pad))
    top_k = max(0, int(top_k))
    top_lead_pad = max(lead_pad, float(top_lead_pad))
    top_tail_pad = max(tail_pad, float(top_tail_pad))
    version = stamp(source)
    folder = root / week / fp.split(":")[1]
    manifest = folder / "fights.json"
    data = info(source)
    duration = float(data["format"]["duration"])
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = sum(s["codec_type"] == "audio" for s in data["streams"])
    fights = delta_force_fights(hits, duration)
    if not fights:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    previous = json.loads(manifest.read_text("utf-8")) if manifest.exists() else {}
    if previous and (previous["version"] != version or previous["fp"] != fp):
        raise ValueError("Recording version differs from saved footage")
    clips = []
    for fight in fights:
        # Top-ranked fights get a ~60s window for the weekly Top 10 (10m target); the rest keep Short context.
        pad_before, pad_after = clip_padding(
            fight["rank"], lead_pad=lead_pad, tail_pad=tail_pad,
            top_k=top_k, top_lead_pad=top_lead_pad, top_tail_pad=top_tail_pad,
        )
        start = max(0, fight["start"] - pad_before)
        end = min(duration, fight["end"] + pad_after)
        name = f"fight-{fight['rank']:03d}-{int(start*1000)}-{int(end*1000)}.mp4"
        final = folder / name
        old = next((c for c in previous.get("clips", []) if c["name"] == name), None)
        if final.exists() and old and digest(final) == old["sha256"]:
            clips.append(old)
            continue
        check_render_space(folder, end - start)
        with TemporaryDirectory(dir=folder) as tmp:
            work = Path(tmp) / name
            encode_video(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(start), "-i", str(source),
                          "-t", str(end - start), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                          "-movflags", "+faststart", str(work)], stage="Saving Delta Force fight")
            check = info(work)
            track = next(s for s in check["streams"] if s["codec_type"] == "video")
            if (abs(float(check["format"]["duration"]) - (end-start)) > .25
                    or any(track[k] != video[k] for k in ("width", "height"))
                    or sum(s["codec_type"] == "audio" for s in check["streams"]) != audio):
                raise ValueError(f"Saved fight failed media validation: {name}")
            work.replace(final)
        clips.append(dict(name=name, start=start, end=end, sha256=digest(final), fight=fight))
    if stamp(source) != version:
        raise ValueError("Recording changed while saving fights")
    entry = dict(fp=fp, version=version, week=week, source=str(source), duration=duration,
                 audio=audio, pad_before=lead_pad, pad_after=tail_pad,
                 top_k_archive=top_k, top_pad_before=top_lead_pad, top_pad_after=top_tail_pad,
                 hits=hits, clips=clips)
    write_json(manifest, entry)
    print(f"Saved {len(clips)} Delta Force fights for {source.name} "
          f"(top {top_k}: +{top_lead_pad:g}s/-{top_tail_pad:g}s, rest: +{lead_pad:g}s/-{tail_pad:g}s)", flush=True)
    return entry


def open_archive(root, record, verify=True):
    """Resolve only files created by the archiver, under this specific week and session."""
    folder = root / record["week"] / record["fp"].split(":")[1]
    if not folder.resolve().is_relative_to(root.resolve()) or folder.resolve() != folder.absolute():
        raise ValueError("Unsafe saved footage location")
    manifest = folder / "fights.json"
    if digest(manifest) != record["manifest_hash"]:
        raise ValueError("Saved footage manifest changed")
    entry = json.loads(manifest.read_text("utf-8"))
    for field in ("fp", "week", "version", "source"):
        if entry[field] != record[field]:
            raise ValueError("Saved footage source mismatch")
    for clip in entry["clips"]:
        file = folder / clip["name"]
        if file.resolve().parent != folder.resolve() or file.is_symlink() or file.suffix != ".mp4":
            raise ValueError("Unsafe saved clip location")
        if verify and digest(file) != clip["sha256"]:
            raise ValueError("Saved fight is missing or changed")
        clip["path"] = file
    return entry


def register(entry, root):
    folder = root / entry["week"] / entry["fp"].split(":")[1]
    return dict(fp=entry["fp"], week=entry["week"], version=entry["version"], source=entry["source"],
                manifest_hash=digest(folder / "fights.json"), count=len(entry["clips"]))


def archive_library(app, input_root, root, state, state_file, minimum_age, excluded, blocked, cached_hits, *,
                    lead_pad=DEFAULT_LEAD_PAD, tail_pad=DEFAULT_TAIL_PAD,
                    top_k=DEFAULT_TOP_K_ARCHIVE, top_lead_pad=DEFAULT_TOP_LEAD_PAD,
                    top_tail_pad=DEFAULT_TOP_TAIL_PAD, week_fn=None):
    """Include sessions already processed by earlier releases and the Shorts experiment."""
    import time
    lead_pad = max(0.0, float(lead_pad))
    tail_pad = max(0.0, float(tail_pad))
    top_k = max(0, int(top_k))
    top_lead_pad = max(lead_pad, float(top_lead_pad))
    top_tail_pad = max(tail_pad, float(top_tail_pad))
    archive = state["_meta"].setdefault("delta_footage", {})
    known = {r["fingerprint"]: r for r in state.values() if isinstance(r, dict) and r.get("fingerprint")}
    for game in input_root.iterdir():
        if not app.is_delta(game.name) or not game.is_dir() or game.resolve() != game.absolute():
            continue
        for path in sorted(game.rglob("*")):
            if path.suffix.lower() not in app.VIDEO_TYPES or not path.is_file():
                continue
            if path.resolve() != path.absolute() or str(path.resolve()).casefold() in excluded:
                continue
            if time.time() - path.stat().st_mtime < minimum_age:
                continue
            path = path.resolve()
            fp = app.file_fingerprint(path)
            prior = known.get(fp, {})
            if prior.get("never_upload") or fp in blocked:
                continue
            previous = archive.get(fp)
            if previous and (previous.get("released") or previous.get("removed")):
                continue
            if previous and previous["version"] == stamp(path):
                try:
                    entry = open_archive(root, previous, verify=False)
                    wide_enough = (float(entry.get("pad_before", 1.0)) + 1e-6 >= lead_pad
                                   and float(entry.get("pad_after", 1.0)) + 1e-6 >= tail_pad
                                   and int(entry.get("top_k_archive", 0)) >= top_k
                                   and float(entry.get("top_pad_before", entry.get("pad_before", 1.0))) + 1e-6 >= top_lead_pad
                                   and float(entry.get("top_pad_after", entry.get("pad_after", 1.0))) + 1e-6 >= top_tail_pad)
                    if wide_enough and all(c["path"].is_file() for c in entry["clips"]):
                        cached_hits[path] = entry["hits"]
                        continue
                except (ValueError, OSError):
                    pass
            week = week_fn(path) if week_fn else app.delta_week(path)
            manifest = root / week / fp.split(":")[1] / "fights.json"
            hits = prior.get("weekly_hits")
            if manifest.exists():
                data = json.loads(manifest.read_text("utf-8"))
                if data["fp"] == fp and data["version"] == stamp(path) and Path(data["source"]) == path:
                    hits = data["hits"]
            with app.media_worker():
                if hits is None:
                    hits = app.detect(path, app.load_feed_templates(app.ROOT.parent / "AutoHighlights"))
                cached_hits[path] = hits
                entry = save_fights(path, fp, week, hits, root, app.media_info,
                                    lead_pad=lead_pad, tail_pad=tail_pad,
                                    top_k=top_k, top_lead_pad=top_lead_pad, top_tail_pad=top_tail_pad)
            if entry:
                archive[fp] = register(entry, root)
                app.save_state(state_file, state)
    return archive


def rendered(app, row):
    if row.get("youtube_id"):
        return True
    path = Path(row.get("reel") or "")
    if not path.is_file() or not path.stat().st_size:
        return False
    expected = row.get("reel_fingerprint")
    if not expected:
        return False
    return expected == (app.file_fingerprint(path) if ":" in expected else digest(path))


def pending_edits(app, state, state_dir, trial_enabled):
    """A scheduled Short still needs its original until a durable render exists."""
    needed = set()
    for key, row in state.items():
        if not isinstance(row, dict) or not app.is_delta(row.get("game")):
            continue
        parent = state.get(row.get("recording_key") or key, {})
        if parent.get("video_type") != "gameplay_recording":
            continue
        if row.get("reel") and not rendered(app, row):
            needed.add(parent.get("fingerprint"))
    plan = state_dir / "retention-v1" / "plan.json"
    if not plan.exists():
        return None if trial_enabled else needed
    for item in json.loads(plan.read_text("utf-8"))["assignments"]:
        row = state.get(item["slot"], {})
        if app.is_delta(item["game"]) and not rendered(app, row):
            needed.add(item["fp"])
    return needed


def confirmed_uploads(api, ids, *, items=None, allow_scheduled=None):
    """Require ownership, successful processing, eligible visibility and uploaded byte count."""
    import storage_cleanup
    from clipsurge import env_config
    if allow_scheduled is None:
        allow_scheduled = env_config.auto_cleanup_allow_scheduled()
    if not ids:
        return {}
    owners = api.channels().list(part="id", mine=True).execute().get("items", [])
    if len(owners) != 1:
        return {}
    confirmed = {}
    if items is None:
        items = storage_cleanup.fetch_statuses(api, ids, details=True)
    for vid in ids:
        item = items.get(vid, {})
        size = int(item.get("fileDetails", {}).get("fileSize") or 0)
        if (item.get("snippet", {}).get("channelId") == owners[0]["id"] and size > 0
                and storage_cleanup.is_youtube_video_safe_to_clean(item, allow_scheduled)[0]):
            confirmed[vid] = size
    return confirmed


def weekly_sources(groups, archives, root, monday, start, completed, excluded, blocked, unsettled):
    """Bring retired originals back into the weekly planner as virtual sessions."""
    weeks = {week: list(paths) for week, paths in groups if week not in completed}
    for fp, record in archives.items():
        path, week = Path(record["source"]), record["week"]
        if (week < start or week >= monday or week in completed or week in unsettled
                or record.get("released") or fp in blocked or str(path).casefold() in excluded):
            continue
        if not path.exists() and (record.get("removed") or record.get("removing") == "verified-edit"):
            weeks.setdefault(week, []).append(path)
    if not weeks:
        return None
    week = min(weeks)
    sources = weeks[week]
    saved = {}
    for fp, record in archives.items():
        path = Path(record["source"])
        if (record["week"] != week or path not in sources or fp in blocked or record.get("released")
                or path.exists() and stamp(path) != record["version"]):
            continue
        saved[path] = open_archive(root, record)
    return week, sources, saved


def release_clips(root, record, entry):
    """Delete only the exact archived segments after a verified weekly publication."""
    folder = root / record["week"] / record["fp"].split(":")[1]
    for cut in entry["clips"]:
        path = cut["path"]
        if path.exists() and digest(path) != cut["sha256"]:
            raise ValueError("Saved fight changed, holding cleanup")
    for cut in entry["clips"]:
        cut["path"].unlink(missing_ok=True)
    (folder / "fights.json").unlink(missing_ok=True)
    for directory in (folder, folder.parent):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()


def decode_ok(path, has_audio):
    """Decode video (and audio when present) end-to-end to catch hidden corruption."""
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-threads", "4", "-i", str(path), "-map", "0:v:0"]
    if has_audio:
        # AAC preroll on stream-copy cuts can overlap the first output packet.
        # Timestamp decoded PCM by sample count for the null muxer only.
        cmd.extend(["-map", "0:a?", "-af", "asetpts=N/SR/TB"])
    # Keep the demuxer's precision so adjacent VFR frames don't round to one tick.
    cmd.extend(["-enc_time_base:v", "demux", "-f", "null", "-"])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode == 0 and not proc.stderr.strip()


def verify_archive_for_deletion(root, record, source, app, info, *,
                                min_lead_pad=DEFAULT_LEAD_PAD, min_tail_pad=DEFAULT_TAIL_PAD,
                                top_k=DEFAULT_TOP_K_ARCHIVE, min_top_lead_pad=DEFAULT_TOP_LEAD_PAD,
                                min_top_tail_pad=DEFAULT_TOP_TAIL_PAD,
                                min_fights=1, long_session_seconds=1200, min_long_session_fights=2,
                                detect_fn=None, decode_fn=decode_ok):
    """Run two independent checks before allowing a raw Delta Force recording to be deleted.

    Pass 1: manifest/SHA-256 integrity, fight/hit coverage, widened padding, and ffprobe stream checks.
    Pass 2: full end-to-end FFmpeg decode plus kill-feed re-detection directly on every saved clip.
    """
    if not source.is_file() or source.is_symlink() or source.resolve() != source:
        return False, "source missing or unsafe", None
    if stamp(source) != record["version"] or app.file_fingerprint(source) != record["fp"]:
        return False, "source changed since archiving", None

    # Pass 1: archive manifest, SHA-256 checksums, coverage, padding, and container metadata.
    try:
        entry = open_archive(root, record, verify=True)
    except (ValueError, OSError, KeyError) as exc:
        return False, f"pass1 archive check failed: {exc}", None

    hits = entry.get("hits") or []
    clips = entry.get("clips") or []
    if not hits or not clips:
        return False, "pass1 hold: zero detected fights/hits", None

    duration = float(entry.get("duration") or 0.0)
    if duration <= 0:
        return False, "pass1 hold: invalid source duration", None
    if any(float(hit["time"]) < -0.05 or float(hit["time"]) > duration + 0.05 for hit in hits):
        return False, "pass1 hold: hit timestamp outside source duration", None

    if float(entry.get("pad_before", 0.0)) + 1e-6 < float(min_lead_pad):
        return False, f"pass1 hold: lead padding {entry.get('pad_before', 0.0)}s < {min_lead_pad}s", None
    if float(entry.get("pad_after", 0.0)) + 1e-6 < float(min_tail_pad):
        return False, f"pass1 hold: tail padding {entry.get('pad_after', 0.0)}s < {min_tail_pad}s", None
    if int(top_k) > 0:
        if int(entry.get("top_k_archive", 0)) < int(top_k):
            return False, f"pass1 hold: top_k_archive {entry.get('top_k_archive', 0)} < {top_k}", None
        if float(entry.get("top_pad_before", 0.0)) + 1e-6 < float(min_top_lead_pad):
            return False, f"pass1 hold: top lead padding {entry.get('top_pad_before', 0.0)}s < {min_top_lead_pad}s", None
        if float(entry.get("top_pad_after", 0.0)) + 1e-6 < float(min_top_tail_pad):
            return False, f"pass1 hold: top tail padding {entry.get('top_pad_after', 0.0)}s < {min_top_tail_pad}s", None

    fights = delta_force_fights(hits, duration)
    required_fights = max(1, int(min_fights))
    if duration >= float(long_session_seconds):
        required_fights = max(required_fights, int(min_long_session_fights))
    if len(fights) < required_fights:
        return False, f"pass1 hold: only {len(fights)} fight(s) detected in {duration/60:.1f}m (min {required_fights})", None

    try:
        src_data = info(source)
        src_video = next(s for s in src_data["streams"] if s["codec_type"] == "video")
        src_audio = sum(s["codec_type"] == "audio" for s in src_data["streams"])
    except Exception as exc:
        return False, f"pass1 source probe failed: {exc}", None

    by_rank = {c.get("fight", {}).get("rank"): c for c in clips}
    for fight in fights:
        clip = by_rank.get(fight["rank"])
        if not clip:
            return False, f"pass1 hold: missing archived clip for fight rank {fight['rank']}", None
        req_lead, req_tail = clip_padding(
            fight["rank"], lead_pad=min_lead_pad, tail_pad=min_tail_pad,
            top_k=top_k, top_lead_pad=min_top_lead_pad, top_tail_pad=min_top_tail_pad,
        )
        want_start = max(0.0, fight["start"] - req_lead)
        want_end = min(duration, fight["end"] + req_tail)
        if clip["start"] > want_start + 0.05 or clip["end"] < want_end - 0.05:
            return False, f"pass1 hold: clip {clip['name']} does not cover widened fight window", None

    for hit in hits:
        when = float(hit["time"])
        if not any(c["start"] - 0.05 <= when <= c["end"] + 0.05 for c in clips):
            return False, f"pass1 hold: detected hit at {when:.2f}s not covered by any saved clip", None

    for clip in clips:
        clip_path = clip["path"]
        if not clip_path.is_file() or not clip_path.stat().st_size:
            return False, f"pass1 hold: clip missing or empty ({clip['name']})", None
        try:
            check = info(clip_path)
            track = next(s for s in check["streams"] if s["codec_type"] == "video")
            expected_len = float(clip["end"]) - float(clip["start"])
            if (abs(float(check["format"]["duration"]) - expected_len) > 0.25
                    or any(track[k] != src_video[k] for k in ("width", "height"))
                    or sum(s["codec_type"] == "audio" for s in check["streams"]) != src_audio):
                return False, f"pass1 hold: clip metadata mismatch ({clip['name']})", None
        except Exception as exc:
            return False, f"pass1 hold: clip probe failed ({clip['name']}): {exc}", None

    # Pass 2: backup check directly on every saved clip (full decode + kill-feed re-detection).
    for clip in clips:
        clip_path = clip["path"]
        try:
            if not decode_fn(clip_path, bool(src_audio)):
                return False, f"pass2 backup check failed: decode error in {clip['name']}", None
        except Exception as exc:
            return False, f"pass2 backup check failed: decode exception in {clip['name']}: {exc}", None
        if detect_fn is not None:
            try:
                recheck = detect_fn(clip_path)
            except Exception as exc:
                return False, f"pass2 backup check failed: re-detect exception in {clip['name']}: {exc}", None
            if not recheck:
                return False, f"pass2 backup check failed: no confirmed kill-feed moment found inside {clip['name']}", None

    return True, "verified", entry


def cleanup_after_scan(app, input_root, root, state, state_file, needed, excluded_paths, blocked_fps,
                       allow_original, *, lead_pad=DEFAULT_LEAD_PAD, tail_pad=DEFAULT_TAIL_PAD,
                       top_k=DEFAULT_TOP_K_ARCHIVE, top_lead_pad=DEFAULT_TOP_LEAD_PAD,
                       top_tail_pad=DEFAULT_TOP_TAIL_PAD,
                       min_fights=1, long_session_seconds=1200, min_long_session_fights=2,
                       detect_fn=None, decode_fn=decode_ok, verify_only=False):
    """Verify backups. Scheduled runs leave deletion to publication-confirmed cleanup."""
    if needed is None:
        return {"deleted": [], "held": []}
    archives = state["_meta"].get("delta_footage", {})
    never_upload_fps = {r.get("fingerprint") for r in state.values()
                        if isinstance(r, dict) and r.get("never_upload") and r.get("fingerprint")}
    deleted, held = [], []
    input_resolved = input_root.resolve()
    for fp, record in archives.items():
        if fp in needed or record.get("removed") or record.get("released"):
            continue
        if verify_only and record.get("verified_manifest") and record["verified_manifest"] == record["manifest_hash"]:
            continue
        if fp in blocked_fps or fp in never_upload_fps:
            continue
        path = Path(record["source"])
        if str(path).casefold() in excluded_paths:
            continue
        if not path.is_relative_to(input_resolved) or path.resolve() != path:
            continue
        relative = path.relative_to(input_resolved)
        if (len(relative.parts) < 2 or not app.is_delta(relative.parts[0])
                or path.suffix.lower() not in app.VIDEO_TYPES or not record.get("count")):
            continue
        if not allow_original(path, fp):
            continue
        if not path.exists() and record.get("removing") == "scan-verified":
            record["removed"] = "scan-verified"
            record.pop("removing", None)
            record.pop("verify_hold", None)
            app.save_state(state_file, state)
            deleted.append(str(path))
            continue
        if not path.is_file():
            continue
        ok, reason, _ = verify_archive_for_deletion(
            root, record, path, app, app.media_info,
            min_lead_pad=lead_pad, min_tail_pad=tail_pad,
            top_k=top_k, min_top_lead_pad=top_lead_pad, min_top_tail_pad=top_tail_pad,
            min_fights=min_fights, long_session_seconds=long_session_seconds,
            min_long_session_fights=min_long_session_fights,
            detect_fn=detect_fn, decode_fn=decode_fn,
        )
        if not ok:
            record["verify_hold"] = reason
            app.save_state(state_file, state)
            held.append((str(path), reason))
            print(f"Holding raw Delta Force recording {path.name}: {reason}", flush=True)
            continue
        record.pop("verify_hold", None)
        if verify_only:
            record["verified_manifest"] = record["manifest_hash"]
            record["verified_at"] = _time.strftime("%Y-%m-%dT%H:%M:%S")
            app.save_state(state_file, state)
            continue
        record["removing"] = "scan-verified"
        record["verified_at"] = _time.strftime("%Y-%m-%dT%H:%M:%S")
        app.save_state(state_file, state)
        if path.resolve() != path or stamp(path) != record["version"] or app.file_fingerprint(path) != fp:
            record.pop("removing", None)
            record["verify_hold"] = "source changed right before unlink"
            app.save_state(state_file, state)
            held.append((str(path), record["verify_hold"]))
            continue
        path.unlink()
        record["removed"] = "scan-verified"
        record.pop("removing", None)
        app.save_state(state_file, state)
        deleted.append(str(path))
        print(f"Deleted raw Delta Force recording {path.name} after 2-pass verified archive ({record['count']} widened clips)", flush=True)
    return {"deleted": deleted, "held": held}


def cleanup(app, input_root, root, state, state_file, confirmed, needed, exclude, allow_original,
            *, require_verified=False, preview=None, protected=(), removed=None):
    if needed is None:
        return
    archives = state["_meta"].get("delta_footage", {})
    sessions, recaps = {}, {}
    for key, row in state.items():
        if (key == "_meta" or not isinstance(row, dict) or row.get("recording_key")
                or not app.is_delta(row.get("game")) or exclude(key, row)
                or row.get("full_session") or row.get("full_metadata_pending")):
            continue
        video_id = row.get("full_youtube_id")
        if not video_id or video_id not in confirmed:
            continue
        if row.get("video_type") == "gameplay_recording":
            sessions[row.get("fingerprint")] = row
        elif row.get("video_type") == "long_form_highlight" and row.get("delta_week"):
            teaser_ready = any(isinstance(child, dict) and child.get("recording_key") == key
                               and child.get("video_type") == "short" and rendered(app, child)
                               for child in state.values())
            if teaser_ready and confirmed[video_id] == row["version"][0]:
                for fp in row.get("saved_sessions", []):
                    recaps[fp] = row
    for fp, record in archives.items():
        if fp in needed or record.get("verify_hold") or (record.get("released") and record.get("removed")):
            continue
        if require_verified and not record.get("removed") and (
                not record.get("verified_manifest") or record["verified_manifest"] != record["manifest_hash"]):
            continue
        path = Path(record["source"])
        if not path.is_relative_to(input_root.resolve()) or path.resolve() != path:
            continue
        relative = path.relative_to(input_root.resolve())
        if (len(relative.parts) < 2 or not app.is_delta(relative.parts[0])
                or path.suffix.lower() not in app.VIDEO_TYPES or not record.get("count")):
            continue
        row, recap = sessions.get(fp), recaps.get(fp)
        if row and path not in protected and not record.get("removed") and allow_original(path, fp):
            video_id = row["full_youtube_id"]
            if (row.get("version") != record["version"] or Path(row["source_path"]) != path
                    or confirmed[video_id] != row.get("full_upload_bytes", record["version"][0])):
                continue
            if not path.exists() and record.get("removing") == video_id:
                if preview is None:
                    record["removed"] = video_id
            elif path.is_file() and stamp(path) == record["version"] and app.file_fingerprint(path) == fp:
                if not record.get("released"):
                    open_archive(root, record)
                if preview is not None:
                    preview(path)
                else:
                    record["removing"] = video_id
                    app.save_state(state_file, state)
                    if path.resolve() != path or stamp(path) != record["version"] or app.file_fingerprint(path) != fp:
                        continue
                    original_bytes = path.stat().st_size
                    path.unlink()
                    if removed:
                        removed(path, original_bytes)
                    record["removed"] = video_id
                    print(f"Removed confirmed Delta Force recording {path.name} ({video_id})", flush=True)
            if record.get("removed"):
                record.pop("removing", None)
                app.save_state(state_file, state)
        if recap and recap["delta_week"] == record["week"] and not record.get("released"):
            video_id = recap["full_youtube_id"]
            manifest = root / record["week"] / fp.split(":")[1] / "fights.json"
            if manifest.exists():
                entry = open_archive(root, record, verify=False)
                if any(c["path"] in protected for c in entry["clips"]):
                    continue
                if preview is not None:
                    for c in entry["clips"]:
                        if c["path"].exists() and digest(c["path"]) != c["sha256"]:
                            raise ValueError("Saved fight changed, holding cleanup")
                    for c in entry["clips"]:
                        if c["path"].exists():
                            preview(c["path"])
                    continue
                record["releasing"] = video_id
                app.save_state(state_file, state)
                sizes = {c["path"]: c["path"].stat().st_size for c in entry["clips"] if c["path"].exists()}
                release_clips(root, record, entry)
                if removed:
                    for file, size in sizes.items():
                        removed(file, size)
            elif record.get("releasing") != video_id:
                continue
            if preview is not None:
                continue
            record["released"] = video_id
            record.pop("releasing", None)
            app.save_state(state_file, state)
            print(f"Released saved fights for {path.name} after weekly video {video_id}", flush=True)
