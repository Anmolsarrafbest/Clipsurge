"""Read-only forecast of rendered uploads, materialized as local hard links."""
from collections import Counter
from datetime import date, timedelta
from html import escape
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

if __package__:
    from .short_titles import public_title
else:
    from short_titles import public_title


def plan(state, config, output, first_day, excluded, priority, shorts_only):
    meta = state.get("_meta", {})
    full_enabled = config.get("upload_edited_highlights", config.get("upload_full_video", False))
    shorts, longs = [], []

    def rendered(path, kind):
        return (path.is_relative_to(output) and len(path.relative_to(output).parts) >= 3
                and path.relative_to(output).parts[1] == kind
                and "Saved Footage" not in path.parts and path.suffix.lower() in
                {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"} and path.is_file())

    for key, row in state.items():
        if key == "_meta" or not isinstance(row, dict) or excluded(key, row):
            continue
        highlight = row.get("video_type") == "long_form_highlight"
        status = row.get("status")
        waiting = (status == "awaiting-upload" or status == "upload-started" and row.get("short_session")
                   or status == "missing-render" and row.get("reel_fingerprint"))
        source = Path(row.get("source_path") or key).resolve()
        if waiting and row.get("short_profile")=="path-b-v1" and not highlight and not row.get("youtube_id") and row.get("reel"):
            reel = Path(row["reel"]).resolve()
            if reel != source and rendered(reel, "Shorts"):
                shorts.append((key, row, reel))

        if not full_enabled or row.get("full_youtube_id") or row.get("recording_key"):
            continue
        attempt = row.get("full_upload_attempt")
        if attempt not in (None, "retry") and not (attempt == "started" and row.get("full_session")):
            continue
        edit = row.get("full_gameplay_export") or {}
        if highlight:
            video = source
        elif (edit.get("session_edit") and edit.get("path") and row.get("edit_digest")
              and row.get("fingerprint") in meta.get("delta_footage", {})
              and config.get("delta_weekly_highlights") and config.get("delta_saved_footage")):
            video = Path(edit["path"]).resolve()
        else:
            continue
        if source.is_file() and rendered(video, "Long Videos") and not shorts_only(config, source, row.get("fingerprint")):
            longs.append((key, row, video))

    entries = []
    full_dates = {}
    full_used = Counter(meta.get("full_uploads_by_date", {}))
    short_used = Counter(meta.get("shorts_by_date", {}))
    experiments = Counter(meta.get("experiment_shorts_by_date", {}))
    full_limit = int(config.get("max_full_uploads_per_day", 1) or 1)
    short_limit = 1
    short_used.update(config.get("reserved_short_days", []))
    longs.sort(key=lambda x: (not (x[1].get("full_gameplay_export") or {}).get("session_edit"),
                              priority(x[0], x[1]), x[1].get("date") or ""))
    for key, row, video in longs:
        day = first_day
        while full_limit > 0 and full_used[day.isoformat()] >= full_limit:
            day += timedelta(days=1)
        full_dates[key] = day
        full_used[day.isoformat()] += 1
        entries.append((day.isoformat(), video))

    shorts.sort(key=lambda x: (bool(x[1].get("experiment")), priority(x[0], x[1])))
    for key, row, video in shorts:
        day = max(first_day, date.fromisoformat(row["not_before_date"])) if row.get("not_before_date") else first_day
        if row.get("require_full_link") and not row.get("full_youtube_id"):
            parent_key = row.get("recording_key") or key
            parent = state.get(parent_key, {})
            if row.get("version") != parent.get("version"):
                continue
            if not parent.get("full_youtube_id"):
                if parent_key not in full_dates:
                    continue
                day = max(day, full_dates[parent_key])
        while ((short_limit > 0 and short_used[day.isoformat()] >= short_limit)
               or (row.get("experiment") and experiments[day.isoformat()] >= 2)):
            day += timedelta(days=1)
        short_used[day.isoformat()] += 1
        if row.get("experiment"):
            experiments[day.isoformat()] += 1
        entries.append((day.isoformat(), video))
    return entries


def display_title(src):
    try:
        data = json.loads((src.parent / "source.json").read_text("utf-8-sig"))
    except (OSError, ValueError):
        return ""
    field = "full_title" if "Long Videos" in src.parts else "title"
    if field == "title" and isinstance(data, dict) and data.get("game"):
        return public_title(src, data["game"], data)
    title = data.get(field) if isinstance(data, dict) else None
    return title.strip() if isinstance(title, str) else ""


def write_indexes(root, current, old):
    marker = "<!doctype html><!-- ClipSurge queue -->"
    days = {}
    for name, src in current.items():
        relative = Path(name)
        link = relative.as_posix().split("/", 1)[1]
        title = display_title(Path(src)) or relative.stem
        kind = "Long video" if "Long Videos" in Path(src).parts else "Short"
        days.setdefault(relative.parts[0], []).append(
            f'<p>{kind} &nbsp; <a href="{quote(link)}">{escape(title)}</a>'
            f'<br><small>{escape(link)}</small></p>')
    for day in days.keys() | {Path(name).parts[0] for name in old}:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        page = root / day / "Queued Videos.html"
        if page.resolve() != page:
            continue
        if page.exists():
            with page.open("rb") as stream:
                if stream.read(len(marker)) != marker.encode():
                    continue
        if day in days:
            page.write_text(marker + '<meta charset="utf-8"><title>Queued Videos</title>'
                            '<style>body{font:18px system-ui;margin:5% auto;max-width:850px}'
                            'p{padding:16px;background:#f3f6fb}small{color:#506175}</style>'
                            f'<h1>Queued for {day}</h1>' + ''.join(days[day]), encoding="utf-8")
        elif page.is_file():
            page.unlink()
            if not any(page.parent.iterdir()):
                page.parent.rmdir()


def sync(output, state_dir, entries):
    root = output / "Queued Videos"
    if root.resolve() != root:
        raise ValueError("Unexpected queue directory redirect")
    root.mkdir(exist_ok=True, parents=True)
    manifest = state_dir / "queue-links.json"
    old = json.loads(manifest.read_text("utf-8")) if manifest.exists() else {}
    counts = Counter((day, src.name.casefold()) for day, src in entries)
    current = {}
    for day, src in entries:
        folder = root / day
        if counts[day, src.name.casefold()] > 1:
            label = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", display_title(src))[:90].strip(" .")
            folder /= f"Short - {label}" if label and "Shorts" in src.parts else (
                f"Long video - {label}" if label else src.parent.name)
        dest = folder / src.name
        n = 1
        while os.path.lexists(dest):
            if dest.resolve() == dest and dest.is_file() and dest.samefile(src):
                break
            n += 1
            dest = folder / f"Video {n}" / src.name
        if dest.resolve() != dest or not dest.is_relative_to(root):
            raise ValueError("Unexpected queue link destination")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            os.link(src, dest)
        current[str(dest.relative_to(root))] = str(src)

    # Only remove links still backed by the original. Leave user files alone.
    for name in old.keys() - current.keys():
        dest = root / name
        src = Path(old[name])
        if (dest.resolve() == dest and dest.is_relative_to(root) and src.is_relative_to(output)
                and not src.is_relative_to(root) and src.is_file() and dest.is_file()
                and dest.samefile(src) and dest.stat().st_nlink > 1):
            dest.unlink()
            for folder in dest.parents:
                if folder == root:
                    break
                try:
                    folder.rmdir()
                except OSError:
                    break
    temp = manifest.with_suffix(".tmp")
    temp.write_text(json.dumps(current, indent=2), encoding="utf-8")
    temp.replace(manifest)
    write_indexes(root, current, old)
