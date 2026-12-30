"""Compare rendered files with the authenticated channel, including external uploads."""
from pathlib import Path
import re

if __package__:
    from .short_titles import public_title, scene_title
else:
    from short_titles import public_title, scene_title


def fetch(api):
    channel, = api.channels().list(mine=True, part="contentDetails").execute()["items"]
    playlist = channel["contentDetails"]["relatedPlaylists"]["uploads"]
    videos = {}
    token = None
    while True:
        page = api.playlistItems().list(part="contentDetails", playlistId=playlist,
                                        maxResults=50, pageToken=token).execute()
        ids = [entry["contentDetails"]["videoId"] for entry in page["items"]]
        if ids:
            result = api.videos().list(
                part="snippet,contentDetails,fileDetails,status,processingDetails", id=",".join(ids),
                fields="items(id,snippet(title,channelId,publishedAt),contentDetails/duration,status(uploadStatus,privacyStatus,publishAt,failureReason,rejectionReason),processingDetails/processingStatus,"
                       "fileDetails(fileSize,videoStreams(widthPixels,heightPixels)))").execute()
            if set(ids) != {v["id"] for v in result["items"]}:
                raise ValueError("Incomplete YouTube upload details")
            for video in result["items"]:
                if video["snippet"]["channelId"] != channel["id"]:
                    raise ValueError("Channel mismatch")
                if video["status"]["uploadStatus"] in ("uploaded", "processed"):
                    videos[video["id"]] = video
        token = page.get("nextPageToken")
        if not token:
            return videos


def normalized(title):
    return " ".join(re.findall(r"\w+", re.sub(r"#\w+", "", title.casefold()).replace("_", " ")))


def seconds(value):
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value)
    if match:
        h, m, s = (int(n or 0) for n in match.groups())
        return h * 3600 + m * 60 + s


def match(videos, path, title, probe, restored_from=None, *, original=None):
    """Return (ID, evidence, confirmed). Titles alone never confirm a duplicate."""
    path = Path(path)
    size = original["size"] if original else path.stat().st_size
    original_duration = original["duration"] if original else None
    scene = normalized(re.sub(r"^\d+[-_ ]+", "", path.stem))
    parent_title = videos.get(restored_from, {}).get("snippet", {}).get("title", "")
    paired = len(scene.split()) >= 2 and normalized(parent_title.split("|")[0]) == scene + " full scene"
    info = None
    uncertain = None
    for vid, video in videos.items():
        remote = video["snippet"]["title"]
        file = video.get("fileDetails", {})
        same_size = size and int(file.get("fileSize") or 0) == size
        same_name = normalized(remote.split("|")[0]) == scene and len(scene.split()) >= 2
        same_title = title and normalized(title) == normalized(remote)
        if not (same_size or same_name or same_title):
            continue
        if info is None:
            info = probe(path)
        stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        duration = seconds(video["contentDetails"]["duration"])
        if duration and abs(duration - (original_duration or float(info["format"]["duration"]))) > 1.1:
            continue
        streams = file.get("videoStreams") or []
        if streams:
            vertical = stream["height"] >= stream["width"]
            if vertical != (streams[0]["heightPixels"] >= streams[0]["widthPixels"]):
                continue
            if duration and same_size:
                return vid, "file size, duration and format", True
            if duration and vertical and paired and same_name and vid != restored_from:
                return vid, "restored scene, duration and vertical format", True
        uncertain = vid, "possible duplicate", False
    return uncertain


def match_short_titles(videos, path, game, data, current, probe):
    """Still recognize older uploads made with the generic scene hook."""
    result = match(videos, path, current, probe)
    if result:
        return result
    previous = scene_title(path, game, data)
    if previous != current:
        return match(videos, path, previous, probe)


def reconcile(videos, state, metadata, probe, excluded):
    """Record external matches separately so they cannot authorize source deletion."""
    changed = False
    for key, row in state.items():
        if key == "_meta" or not isinstance(row, dict) or excluded(key, row):
            continue
        highlight = row.get("video_type") == "long_form_highlight"
        candidates = []
        if (not highlight and not row.get("youtube_id") and row.get("reel")
                and (row.get("status") == "awaiting-upload"
                     or row.get("status") == "upload-started" and row.get("short_session")
                     or row.get("status") == "missing-render" and row.get("reel_fingerprint"))):
            candidates.append(("short", Path(row["reel"])))
        edit = row.get("full_gameplay_export") or {}
        if (not row.get("recording_key") and not row.get("full_youtube_id")
                and row.get("full_upload_attempt") in (None, "retry", "started")):
            if highlight:
                candidates.append(("full", Path(row.get("source_path") or key)))
            elif edit.get("session_edit") and edit.get("path"):
                candidates.append(("full", Path(edit["path"])))
        for kind, path in candidates:
            if not path.is_file():
                continue
            short = kind == "short"
            data = metadata(path)
            title = data.get("title" if short else "full_title") or row.get("title", "")
            result = match(videos, path, title, probe, row.get("restored_from") if short else None)
            if short and not result:
                game = row.get("game") or "Gaming"
                current = public_title(path, game, data)
                result = match_short_titles(videos, path, game, data, current, probe)
            if result:
                record(row, kind, path, result)
                changed = True
    return changed


def mark_sent(state, path, vid, kind):
    """Close other entries for the same file before YouTube's playlist updates."""
    for key, row in state.items():
        if key == "_meta" or not isinstance(row, dict):
            continue
        if kind == "short":
            if row.get("youtube_id") or row.get("status") != "awaiting-upload":
                continue
            other = row.get("reel")
        else:
            if row.get("full_youtube_id") or row.get("recording_key"):
                continue
            if row.get("video_type") == "long_form_highlight":
                other = row.get("source_path") or key
            else:
                other = (row.get("full_gameplay_export") or {}).get("path")
        try:
            if other and Path(path).samefile(other):
                record(row, kind, path, (vid, "same file uploaded this run", True))
        except OSError:
            continue


def record(row, kind, path, result):
    vid, reason, confirmed = result
    row[kind + "_channel_match"] = {"id": vid, "reason": reason, "confirmed": confirmed}
    if kind == "short":
        row["status"] = "already-uploaded" if confirmed else "upload-needs-review"
    else:
        row["full_upload_attempt"] = "already-uploaded" if confirmed else "review"
    print(f"Skipping {Path(path).name} ({reason}): https://youtu.be/{vid}", flush=True)
