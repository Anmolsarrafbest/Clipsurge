"""Nightly storage reclamation. Only ledger-bound media and dedicated scratch paths."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import json
import re

from clipsurge import env_config

ROOT = Path(__file__).resolve().parents[2]
DONE = {"uploaded", "fully_uploaded", "long_form_uploaded", "processed", "published",
        "completed", "complete", "succeeded", "success", "disabled", "skipped", "not_requested"}


def is_youtube_video_safe_to_clean(video_item, allow_scheduled=True) -> tuple[bool, str]:
    if not video_item or not video_item.get("id"):
        return False, "missing video"
    status = video_item.get("status") or {}
    if status.get("uploadStatus") != "processed" or status.get("failureReason") or status.get("rejectionReason"):
        return False, "upload incomplete or failed"
    if (video_item.get("processingDetails") or {}).get("processingStatus", "succeeded") != "succeeded":
        return False, "processing incomplete"
    if status.get("privacyStatus") == "public":
        return True, "public"
    if allow_scheduled and status.get("privacyStatus") == "private" and str(status.get("publishAt") or "").strip():
        return True, "scheduled"
    return False, "ineligible visibility"


def fetch_statuses(api, ids, *, details=False):
    ids = sorted(set(filter(None, ids)))
    results = {}
    part = "status,processingDetails"
    kwargs = {}
    if details:
        part += ",snippet,fileDetails"
        kwargs["fields"] = "items(id,status,processingDetails/processingStatus,snippet/channelId,fileDetails/fileSize)"
    for offset in range(0, len(ids), 50):
        batch = ids[offset:offset+50]
        page = api.videos().list(part=part, id=",".join(batch), **kwargs).execute()
        for item in page.get("items", []):
            if item.get("id") in batch:
                results[item["id"]] = item
    return results


def targets_pending(row):
    for field in ("upload_targets", "targets", "uploads", "platforms", "secondary_uploads"):
        targets = row.get(field) or {}
        for target in targets.values() if isinstance(targets, dict) else targets:
            if isinstance(target, dict):
                if target.get("enabled") is False:
                    continue
                target = target.get("status", target.get("state"))
            if str(target).lower() not in DONE:
                return True
    return any(row.get(k) for k in ("pending_targets", "pending_uploads", "full_session",
                                     "short_session", "full_metadata_pending", "uploading"))


def references(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from references(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from references(v)
    elif isinstance(value, str) and value.lower().endswith((".mp4", ".mkv", ".wav", ".mov", ".jpg")):
        yield Path(value).absolute()


def pending_paths(state):
    paths = set()
    for key, row in state.items():
        if key == "_meta" or not isinstance(row, dict):
            continue
        if (str(row.get("longform_status") or "").upper() in {"HOLD", "PUBLISH"}
                and not row.get("status") and not row.get("reel") and not row.get("video_type")
                and not row.get("pending_candidates") and not row.get("unrendered_shorts")
                and not targets_pending(row) and not row.get("never_upload")):
            continue
        complete = (row["status"] in DONE if row.get("status")
                    else bool(row.get("youtube_id") or row.get("full_youtube_id")))
        if (row.get("pending_candidates") or row.get("unrendered_shorts")
                or targets_pending(row) or row.get("never_upload") or not complete
                or (row.get("reel") and not row.get("youtube_id"))
                or (row.get("video_type") == "short" and not row.get("youtube_id"))):
            paths.update(references([key, row]))
            parent = state.get(row.get("recording_key"), {})
            if not row.get("youtube_id"):
                paths.update(references(parent))
            for fp in row.get("saved_sessions", []):
                archive = state.get("_meta", {}).get("delta_footage", {}).get(fp, {})
                paths.update(references(archive.get("source")))
    return paths | {p.resolve() for p in paths}


def pending_reference(state, path):
    return Path(path).absolute() in pending_paths(state)


def _parse_iso_utc(raw):
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def can_delete_raw(
    row,
    *,
    pending_candidates: int = 0,
    unrendered_shorts: int = 0,
    episodes_verified: bool = False,
    now=None,
    grace_days: int | None = None,
) -> tuple[bool, str]:
    """Unified raw-recording deletion gate honoring pending Shorts and HOLD grace window."""
    if int(pending_candidates) > 0:
        return False, f"{int(pending_candidates)} pending candidate(s) remain"
    if int(unrendered_shorts) > 0:
        return False, f"{int(unrendered_shorts)} unrendered Short(s) remain"
    if not isinstance(row, dict):
        return (True, "episodes verified") if episodes_verified else (False, "episodes not verified")
    status = str(row.get("longform_status") or "").strip().upper()
    if status == "HOLD":
        days = env_config.longform_hold_grace_days(0) if grace_days is None else int(grace_days)
        if days <= 0:
            return False, "HOLD manual-only deletion (LONGFORM_HOLD_GRACE_DAYS=0)"
        held_dt = _parse_iso_utc(row.get("held_since"))
        if held_dt is None:
            return False, "HOLD missing held_since timestamp"
        ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        age_sec = (ref_now - held_dt).total_seconds()
        if age_sec >= days * 86400:
            return True, f"HOLD grace expired ({age_sec/86400:.1f}d >= {days}d)"
        return False, f"HOLD within {days}d grace window ({age_sec/86400:.1f}d elapsed)"
    if status == "PUBLISH":
        if episodes_verified:
            return True, "all published episodes verified on YouTube"
        return False, "waiting for published episodes to process on YouTube"
    if episodes_verified:
        return True, "episodes verified on YouTube"
    return False, "long-form episodes not verified"


def _source_pending_counts(state, source_path: Path, fp: str | None = None, *, state_dir=None) -> tuple[int, int]:
    """Count pending candidate reviews and unrendered Shorts tied to one raw recording."""
    target_abs = str(source_path.absolute()).casefold()
    target_res = str(source_path.resolve()).casefold() if source_path.exists() else target_abs
    parent_keys = set()
    pending_cands = 0
    unrendered = 0
    for key, row in (state or {}).items():
        if key == "_meta" or not isinstance(row, dict):
            continue
        sp = str(row.get("source_path") or "").casefold()
        matches_src = (
            (fp and row.get("fingerprint") == fp)
            or (sp and sp in {target_abs, target_res})
        )
        if matches_src:
            parent_keys.add(key)
            pending_cands += int(row.get("pending_candidates") or 0)
            unrendered += int(row.get("unrendered_shorts") or 0)
            if row.get("status") in {"candidate-pending", "coop-review-pending", "pending-candidates"}:
                pending_cands += 1
            if row.get("reel") and not Path(row["reel"]).is_file() and not row.get("youtube_id"):
                unrendered += 1
    for key, row in (state or {}).items():
        if key == "_meta" or not isinstance(row, dict):
            continue
        if row.get("recording_key") in parent_keys and (row.get("reel") or row.get("video_type") == "short"):
            if not row.get("youtube_id") and (not row.get("reel") or not Path(row["reel"]).is_file()):
                unrendered += 1
    if state_dir:
        if __package__:
            from . import candidate_state
        else:
            import candidate_state
        directory = candidate_state.directory_for(state_dir, source_path)
        if (directory / "candidates.json").exists():
            record = candidate_state.read_saved(directory, source_path)
            if record.get("offline"):
                pending_cands += 1
            else:
                queue_file = Path(state_dir) / "away-out-queue.json"
                queue = json.loads(queue_file.read_text("utf8")) if queue_file.is_file() else {}
                pending, outstanding = candidate_state.counts(record, verify_files=True, queue=queue)
                pending_cands += pending
                unrendered += outstanding
        else:
            # A pre-migration review is never evidence of completion.
            for path in (Path(state_dir) / "coop-review").glob("*/candidates.json"):
                review = json.loads(path.read_text(encoding="utf8"))
                if str(review.get("source", "")).casefold() in {target_abs, target_res}:
                    pending_cands += 1
                    break
    return pending_cands, unrendered


def old_enough(row, field, now):
    raw = row.get(field)
    if not raw and field == "full_uploaded_at" and not row.get("reel"):
        raw = row.get("uploaded_at")
    raw = raw or row.get("uploaded_on")
    if not raw:
        return False
    try:
        when = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
        if len(str(raw)) == 10:
            when += timedelta(days=1)
        return now - when >= timedelta(minutes=env_config.auto_cleanup_min_age_minutes())
    except (ValueError, OverflowError):
        return False


def regular(path, root):
    return (path.is_absolute() and path.is_relative_to(root) and path.resolve() == path
            and path.is_file() and path.stat().st_nlink == 1)


def export_path(path, root):
    if not regular(path, root) or path.suffix.lower() not in (".mp4", ".mkv"):
        return False
    parts = path.relative_to(root).parts
    return (len(parts) >= 3 and parts[1] in ("Shorts", "Long Videos")
            and not any(re.search("queue|review|held|saved footage|draft", p, re.I) for p in parts[:-1]))


def stale_files(folder, now):
    cutoff = now.timestamp() - env_config.auto_cleanup_cache_max_age_days() * 86400
    if not folder.is_dir() or folder.resolve() != folder:
        return
    for path in folder.rglob("*"):
        if not regular(path, folder) or path.stat().st_mtime >= cutoff:
            continue
        if any(re.search("queue|review|state|model|token|credential|demucs|whisper", p, re.I)
               for p in path.relative_to(folder).parts):
            continue
        if path.parent != folder and path.parent.stat().st_mtime >= cutoff:
            continue
        if (path.suffix.lower() == ".wav" or
                re.search(r"^(?:temp|tmp|partial)[-_.].*mp4$|\.tmp\.mp4$|^contact[-_ ]?sheet.*\.jpg$", path.name, re.I)):
            yield path


def run_storage_cleanup(state, youtube_client, *, output_root=None, state_file=None,
                        input_root=None, config=None, app=None, temp_root=None,
                        dry_run=False, local_only=False, now=None):
    now = now or datetime.now(timezone.utc)
    output = Path(output_root or ROOT/"exports").absolute()
    config = config or {}
    counts = Counter()
    preview = dry_run or local_only
    prefix = "[cleanup][DRY-RUN]" if preview else "[cleanup]"
    protected = pending_paths(state)
    protected.update(references(config.get("priority_uploads", [])))
    protected.update(references(config.get("preview_only", [])))
    protected.update(references(config.get("never_upload", [])))
    candidates = []
    episodes = []
    documents = {}
    enabled = env_config.auto_cleanup_uploaded_exports()
    scheduled = env_config.auto_cleanup_allow_scheduled()

    def record(path, kind, size):
        counts[kind] += 1
        counts["bytes"] += size
        print(f"{prefix} {'Would remove' if preview else 'Removed'} {path} ({size/1e9:.9f} GB)")

    def skip(path, reason):
        counts["skip"] += 1
        if preview:
            print(f"{prefix} Skipped {path}: {reason}")

    def add(row, file, vid, digest, time_field="uploaded_at", document=None, marker=None):
        marker = row if marker is None else marker
        if not enabled or not vid or not file or marker.get("local_file_cleaned_at"):
            return
        path = Path(file)
        if not path.is_file():
            return
        if not old_enough(row, time_field, now):
            skip(path, "too recent (waiting for min age)")
            return
        if not export_path(path, output) or targets_pending(row) or row.get("never_upload") or not digest:
            reason = (
                "targets pending" if targets_pending(row)
                else "never_upload set" if row.get("never_upload")
                else "missing digest" if not digest
                else "not an eligible export path"
            )
            skip(path, reason)
            protected.add(path)
            return
        candidates.append((path, vid, digest, marker, document))

    for key, row in state.items():
        if key == "_meta" or not isinstance(row, dict):
            continue
        short = row.get("reel") or (row.get("source_path") if row.get("video_type") == "priority_short" else None)
        add(row, short, row.get("youtube_id"), row.get("reel_fingerprint") or row.get("fingerprint"))
        edit = row.get("full_gameplay_export") or {}
        full = edit.get("path") or (row.get("source_path") if row.get("video_type") == "long_form_highlight" else None)
        add(row, full, row.get("full_youtube_id"), row.get("edit_digest") or edit.get("fingerprint")
            or row.get("fingerprint"), "full_uploaded_at", marker=edit if edit else row)

    if state_file:
        directory = state_file.parent
        coop = directory/"away-out-queue.json"
        if coop.is_file():
            import away_out_queue
            documents[coop] = json.loads(coop.read_text(encoding="utf-8-sig"))
            for name, row in documents[coop].items():
                if row.get("status") != "uploaded" or Path(name).name != name:
                    protected.update(references(row))
                    continue
                path = away_out_queue.export_folder(row)/name
                add(row, path, row.get("youtube_id"), row.get("approved_sha256"), document=coop)
        links = directory/"queue-links.json"
        if links.is_file():
            protected.update(references(json.loads(links.read_text(encoding="utf-8-sig"))))
        for manifest in (output/"longform_episodes").glob("*_schedule.json"):
            rows = documents[manifest] = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if rows and rows[0].get("source"):
                episodes.append((manifest, rows))
            for row in rows:
                if not row.get("video_id") or targets_pending(row):
                    protected.update(references(row.get("file")))
                add(row, row.get("file"), row.get("video_id"), row.get("sha256"), document=manifest)

    archives = state.get("_meta", {}).get("delta_footage", {})
    delta_ids = set()
    if archives and app and config.get("delta_saved_footage"):
        for row in state.values():
            if not row.get("full_youtube_id") or targets_pending(row):
                continue
            if (any(fp in archives and not archives[fp].get("released") for fp in row.get("saved_sessions", []))
                    or (row.get("fingerprint") in archives and not archives[row["fingerprint"]].get("removed"))):
                delta_ids.add(row["full_youtube_id"])
    # Conflicting ownership of a render is ambiguous, even when one upload succeeded.
    frequencies = Counter(path for path, *_ in candidates)
    protected.update(path for path, n in frequencies.items() if n > 1)
    ids = {vid for path, vid, *_ in candidates if path not in protected} | delta_ids
    ids.update(r.get("video_id") for _, rows in episodes
               if Path(rows[0]["source"]).is_file() for r in rows)
    videos = {} if local_only else fetch_statuses(youtube_client, ids, details=bool(delta_ids))

    def show_raw(path):
        record(path, "raw", path.stat().st_size)

    if app and state_file and input_root:
        import episode_splitter as es
        if input_root == es.RECORDINGS and output == es.EXPORTS and state_file.parent == es.STATE:
            for manifest, rows in episodes:
                source = Path(rows[0]["source"])
                if not source.is_file():
                    continue
                # Only pass a path discovered independently under the recording root.
                files = [Path(r["file"]) for r in rows]
                if (not all(r.get("sha256") for r in rows) or any(targets_pending(r) for r in rows)
                        or any(p in protected and r.get("video_id") for p,r in zip(files,rows))):
                    protected.update(files)
                    continue
                removed = False
                for video, _, fp in es.discover(input_root, config, state):
                    if video == source and fp == rows[0]["fp"]:
                        size = video.stat().st_size
                        removed = es.retire(video, manifest, config, state, videos,
                                            preview=show_raw if preview else None, protected=protected)
                        if removed and not preview:
                            record(video, "raw", size)
                        break
                if not removed:
                    protected.update(files)
                    counts["skip"] += 1
        if delta_ids and not local_only:
            df = app.delta_footage
            confirmed = df.confirmed_uploads(youtube_client, delta_ids, items=videos, allow_scheduled=scheduled)
            needed = df.pending_edits(app, state, state_file.parent, False)
            if needed is not None:
                needed.update(fp for fp, archive in archives.items() if Path(archive["source"]) in protected)
            excluded = app.upload_exclusions(state, config)[-1]
            df.cleanup(app, input_root, output/"Delta-Force"/"Saved Footage", state, state_file,
                       confirmed, needed, excluded, lambda path, fp: not app.shorts_only(config, path, fp),
                       require_verified=True, preview=show_raw if preview else None, protected=protected,
                       removed=lambda path, size: record(path, "raw", size))

    for path, vid, digest, marker, document in candidates:
        safe, yt_reason = is_youtube_video_safe_to_clean(videos.get(vid), scheduled)
        if path in protected:
            skip(path, "protected by pending reference/Shorts")
            continue
        if not safe:
            skip(path, f"YouTube status ineligible ({yt_reason})")
            continue
        if not export_path(path, output):
            skip(path, "not an eligible export path")
            continue
        before = path.stat()
        if ":" in digest and app:
            actual = app.file_fingerprint(path)
        else:
            with path.open("rb") as handle:
                actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != digest or before.st_size <= 0:
            counts["skip"] += 1
            continue
        side = path.with_suffix(".wav")
        media = [path]
        if (regular(side, output) and side not in protected
                and not any(side.with_suffix(ext).exists() for ext in (".mp4", ".mkv") if side.with_suffix(ext) != path)):
            media.insert(0, side)
        if (not regular(path, output) or path.stat().st_ino != before.st_ino
                or path.stat().st_mtime_ns != before.st_mtime_ns):
            raise ValueError("Export changed during cleanup")
        freed = 0
        for file in media:
            size = file.stat().st_size
            if not preview:
                file.unlink()
            record(file, "exports" if file == path else "sidecars", size)
            freed += size
        # Also remove thumbnail sidecars (youtube-<id>.jpg/.png, <stem>.jpg/.png) and source.json
        # when no other video remains in that folder, then prune empty parent folders inside output.
        thumb_names = [
            f"youtube-{vid}.jpg", f"youtube-{vid}.png",
            f"{path.stem}.jpg", f"{path.stem}.png",
        ]
        for tname in thumb_names:
            tfile = path.parent / tname
            if regular(tfile, output) and tfile not in protected:
                tsize = tfile.stat().st_size
                if not preview:
                    tfile.unlink()
                record(tfile, "sidecars", tsize)
                freed += tsize
        if not preview:
            other_videos = [
                p for p in path.parent.iterdir()
                if p.is_file() and p.suffix.lower() in (".mp4", ".mkv")
            ] if path.parent.is_dir() else []
            if not other_videos:
                src_json = path.parent / "source.json"
                if regular(src_json, output) and src_json not in protected:
                    sj_size = src_json.stat().st_size
                    src_json.unlink()
                    record(src_json, "sidecars", sj_size)
                    freed += sj_size
            # Walk up removing empty folders inside exports/<game>/(Shorts|Long Videos)/.
            cur = path.parent
            while cur != output and cur.is_relative_to(output):
                rel_parts = cur.relative_to(output).parts
                if len(rel_parts) <= 2:
                    break
                try:
                    cur.rmdir()
                except OSError:
                    break
                cur = cur.parent
            marker.update(local_file_cleaned_at=now.isoformat(), freed_bytes=freed)
            if document:
                from episode_splitter import save
                save(document, documents[document])
            elif state_file:
                app.save_state(state_file, state)

    # Check HOLD long-form raw recordings (never deletes before grace expiry or while Shorts depend on raw).
    if input_root:
        in_root = Path(input_root).absolute()
        changed_hold = False
        for key, row in list(state.items()):
            if key == "_meta" or not isinstance(row, dict):
                continue
            if str(row.get("longform_status") or "").upper() != "HOLD":
                continue
            if row.get("raw_cleaned_at") or not row.get("source_path"):
                continue
            src = Path(row["source_path"])
            if not src.is_file() or not regular(src, in_root):
                continue
            if src in protected or src.resolve() in protected:
                skip(src, "protected by pending reference")
                continue
            if (not app or not state_file or not row.get("fingerprint")
                    or app.file_fingerprint(src) != row["fingerprint"]):
                skip(src, "source identity not verified")
                continue
            if app.content_modes.mode_for(row.get("game") or src.parent.name) == app.content_modes.COOP:
                if __package__:
                    from . import candidate_state
                else:
                    import candidate_state
                directory = candidate_state.directory_for(state_file.parent, src)
                if not candidate_state.read_saved(directory, src):
                    skip(src, "missing co-op review")
                    continue
            p_cands, u_shorts = _source_pending_counts(state, src, row.get("fingerprint"),
                                                        state_dir=state_file.parent if state_file else None)
            ok, reason = can_delete_raw(
                row,
                pending_candidates=p_cands,
                unrendered_shorts=u_shorts,
                episodes_verified=False,
                now=now,
            )
            if not ok:
                skip(src, reason)
                continue
            size = src.stat().st_size
            if not preview:
                src.unlink()
                row["raw_cleaned_at"] = now.isoformat()
                row["raw_freed_bytes"] = size
                changed_hold = True
            record(src, "raw", size)
        if changed_hold and not preview and state_file and app:
            app.save_state(state_file, state)

    folder = temp_root or (ROOT/"data"/"cache"/"tmp" if output == ROOT/"exports" else None)
    if folder:
        for path in stale_files(Path(folder), now):
            if path in protected:
                continue
            size = path.stat().st_size
            if not preview:
                path.unlink()
            record(path, "temp", size)
    # Automatically prune stale synthetic pytest artifacts (never touches library/jobs/junctions).
    if output == ROOT / "exports":
        cutoff_ts = now.timestamp() - env_config.auto_cleanup_cache_max_age_days() * 86400
        for scratch_sub in ("test-artifacts",):
            s_root = ROOT / "data" / scratch_sub
            if not s_root.is_dir() or s_root.resolve() != s_root:
                continue
            for path in s_root.rglob("*"):
                if not regular(path, s_root) or path.stat().st_mtime >= cutoff_ts:
                    continue
                if path in protected:
                    continue
                size = path.stat().st_size
                if not preview:
                    path.unlink()
                record(path, "temp", size)
    print(f"{prefix} Freed {counts['bytes']/1e9:.2f} GB ({counts['exports']} exports, "
          f"{counts['raw']} raw/weekly files, {counts['temp']} stale temps); "
          f"skipped {counts['skip']} still-processing/pending.")
    return counts
