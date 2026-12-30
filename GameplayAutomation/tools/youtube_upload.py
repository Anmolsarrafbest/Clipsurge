"""Dedicated OAuth and upload for GameplayAutomation."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import re
import socket
import os
import subprocess
import sys
from pathlib import Path

if __package__:
    from . import publication_gate, content_modes, vertical_renderer
    from .short_titles import public_title, short_description
else:
    import publication_gate, content_modes, vertical_renderer
    from short_titles import public_title, short_description

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import HttpRequest, MediaFileUpload
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from httplib2 import Http, ServerNotFoundError
from google_auth_httplib2 import AuthorizedHttp

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "youtube-secrets"
TOKEN = SECRETS / "token.json"
CLIENT = SECRETS / "desktop-client.json"
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
YOUTUBE_READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
SCOPES = ["https://www.googleapis.com/auth/youtube", ANALYTICS_SCOPE, YOUTUBE_READ_SCOPE]


class AnalyticsUnavailable(RuntimeError):
    """The local token is missing the optional Analytics permission."""


def ready():
    return TOKEN.is_file()


def authorize():
    client = json.loads(CLIENT.read_text(encoding="utf-8-sig"))
    if "installed" not in client:
        raise ValueError("Use a Desktop app OAuth client JSON.")
    flow = InstalledAppFlow.from_client_config(client, SCOPES)
    credentials = flow.run_local_server(host="127.0.0.1", port=0, prompt="consent")
    if not credentials.refresh_token:
        raise RuntimeError("Google did not grant an offline refresh token.")
    temporary = TOKEN.with_suffix(".tmp")
    temporary.write_text(credentials.to_json(), encoding="utf-8")
    temporary.replace(TOKEN)
    print("YouTube connected for GameplayAutomation.")


def _client():
    if os.getenv("CLIPSURGE_OFFLINE") == "1":
        raise RuntimeError("YouTube access is disabled in local-only mode")
    auth = Credentials.from_authorized_user_file(str(TOKEN))
    transport = Http(timeout=60)
    # YouTube uses 308 to acknowledge a partial upload, even without a Location header.
    transport.redirect_codes = transport.redirect_codes - {308}
    return build("youtube", "v3", http=AuthorizedHttp(auth, http=transport), cache_discovery=False)


def youtube_analytics_client():
    if not ready():
        raise AnalyticsUnavailable("Connect YouTube to read channel analytics.")
    auth = Credentials.from_authorized_user_file(str(TOKEN))
    if not auth.has_scopes([ANALYTICS_SCOPE, YOUTUBE_READ_SCOPE]):
        raise AnalyticsUnavailable("Run Connect-YouTube.bat to grant read-only Analytics access.")
    return build("youtubeAnalytics", "v2", http=AuthorizedHttp(auth, http=Http(timeout=15)),
                 cache_discovery=False)


def short_publication_details(video_ids):
    """Recover timestamps and runtimes for legacy ledger rows via the channel's own videos."""
    result = {}
    with _client() as youtube:
        for left in range(0, len(video_ids), 50):
            rows = youtube.videos().list(
                part="snippet,contentDetails,status", id=",".join(video_ids[left:left + 50]),
            ).execute().get("items", ())
            for row in rows:
                snippet = row["snippet"]
                if row["status"]["privacyStatus"] == "public":
                    result[row["id"]] = {
                        "published_at": snippet["publishedAt"],
                        "duration": row["contentDetails"]["duration"],
                    }
    return result


def token_version():
    try:
        stat = TOKEN.stat()
    except FileNotFoundError:
        return None
    return [stat.st_mtime_ns, stat.st_size]


def channel_failure(error):
    if isinstance(error, RefreshError) and any(
        code in str(error) for code in ("invalid_grant", "invalid_client", "unauthorized_client")
    ):
        return "reconnect"
    if isinstance(error, HttpError):
        reason = str(getattr(error, "error_details", None) or error.reason)
        if any(code in reason for code in ("quotaExceeded", "dailyLimitExceeded")):
            return "daily-quota"
        if "uploadLimitExceeded" in reason:
            return "upload-limit"
        if error.resp.status == 429 or any(code in reason for code in ("rateLimitExceeded", "userRateLimitExceeded")):
            return "rate-limit"
    return None


def retry_delay(error, default):
    value = error.resp.get("retry-after")
    if not value:
        return default
    try:
        return max(default, int(value))
    except ValueError:
        try:
            return max(default, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return default


def upload_failure(error, has_session):
    """Classify failures where retrying cannot create another video."""
    if channel_failure(error):
        return "retry"
    if isinstance(error, (socket.gaierror, ServerNotFoundError, ConnectionRefusedError, RefreshError)):
        return "retry"
    if isinstance(error, HttpError):
        status = error.resp.status
        if status == 401:
            return "retry"
        if status in (400, 413, 415):
            return "invalid"
        if status in (403, 404, 410):
            return "review"
    return "retry" if has_session else "review"


class UploadTransport:
    """Record a session before the first media chunk can be sent."""

    def __init__(self, http, remember):
        self.http = http
        self.remember = remember

    def request(self, uri, method="GET", **kwargs):
        response, content = self.http.request(uri, method, **kwargs)
        if ((method == "POST" and response.status == 200) or response.status == 308):
            if response.get("location"):
                self.remember(response["location"])
        return response, content


def send_video(request, session_uri, save_session, report=None):
    """Persist the resumable URL and query the server offset when resuming."""
    if session_uri:
        request.resumable_uri = session_uri
        request._in_error_state = True
    response = None
    known_uri = session_uri

    def remember(uri):
        nonlocal known_uri
        if uri and uri != known_uri:
            if save_session is not None:
                save_session(uri)
            known_uri = uri

    kwargs = {"num_retries": 3}
    if isinstance(request, HttpRequest):
        kwargs["http"] = UploadTransport(request.http, remember)
    while response is None:
        try:
            status, response = request.next_chunk(**kwargs)
        finally:
            remember(getattr(request, "resumable_uri", None))
        if status and report:
            report(int(status.progress() * 100))
    return response["id"]


def _clean_title(raw_name, game):
    clean = re.sub(r"[#_]+", " ", str(raw_name or "")).strip()
    clean = re.sub(r"\s+", " ", clean)
    if not clean:
        return f"{game} Full Gameplay"[:100]
    if game.casefold() in clean.casefold():
        return clean[:100]
    return f"{game} - {clean}"[:100]


def get_or_create_playlist(youtube, title="Recording", privacy="public"):
    """Return existing playlist ID matching `title` (case-insensitive), or create it."""
    token = None
    while True:
        resp = youtube.playlists().list(
            part="snippet,status", mine=True, maxResults=50, pageToken=token
        ).execute()
        for item in resp.get("items", []):
            if (item.get("snippet", {}).get("title") or "").strip().casefold() == title.strip().casefold():
                return item["id"]
        token = resp.get("nextPageToken")
        if not token:
            break
    created = youtube.playlists().insert(
        part="snippet,status",
        body={
            "snippet": {"title": title, "description": f"Full gameplay recordings ({title})."},
            "status": {"privacyStatus": privacy},
        },
    ).execute()
    return created["id"]


def build_thumbnail(source_path, game, out_path, title=None, timestamp=None):
    """Extract a crisp 1280x720 JPEG (< 2 MB) thumbnail locally with FFmpeg + OpenCV."""
    import cv2
    import numpy as np

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seek = max(5.0, float(timestamp)) if timestamp is not None else 30.0
    tmp_png = out_path.with_suffix(".raw.png")
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-ss", f"{seek:.2f}", "-i", str(source_path),
        "-frames:v", "1", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
        str(tmp_png),
    ]
    from clipsurge.video_gpu import run_video
    r = run_video(cmd, capture_output=True, timeout=30)
    if r.returncode != 0 or not tmp_png.is_file():
        # Fallback near start if timestamp was beyond video length
        run_video(
            ["ffmpeg", "-y", "-v", "error", "-ss", "2", "-i", str(source_path),
             "-frames:v", "1", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
             str(tmp_png)],
            capture_output=True, timeout=30,
        ).check_returncode()
    img = cv2.imread(str(tmp_png))
    tmp_png.unlink(missing_ok=True)
    if img is None:
        raise RuntimeError("Could not decode frame for thumbnail")

    # Mild contrast & vibrancy boost
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.18, 0, 255)
    hsv[:, :, 2] = np.clip(hsv[:, :, 2] * 1.05, 0, 255)
    img = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)

    # Bottom gradient bar + clean bold game/title badge
    overlay = img.copy()
    cv2.rectangle(overlay, (0, 540), (1280, 720), (12, 14, 20), -1)
    img = cv2.addWeighted(overlay, 0.65, img, 0.35, 0)
    label = (title or f"{game} Full Gameplay")[:48]
    cv2.putText(img, game.upper()[:28], (44, 608), cv2.FONT_HERSHEY_DUPLEX, 1.0, (90, 220, 255), 2, cv2.LINE_AA)
    cv2.putText(img, label, (44, 668), cv2.FONT_HERSHEY_DUPLEX, 1.25, (255, 255, 255), 3, cv2.LINE_AA)

    for q in (92, 85, 75):
        cv2.imwrite(str(out_path), img, [cv2.IMWRITE_JPEG_QUALITY, q])
        if out_path.stat().st_size < 2 * 1024 * 1024:
            break
    return out_path


def reel_metadata(reel):
    if not reel:
        return {}
    path = Path(reel).parent / "source.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        print(f"Ignoring unreadable export metadata {path}: {type(exc).__name__}", file=sys.stderr, flush=True)
        return {}
    if not isinstance(data, dict):
        return {}
    title = data.get("title")
    start = data.get("start")
    metadata = {
        "title": title.strip() if isinstance(title, str) else "",
        "mode": data.get("mode") if isinstance(data.get("mode"), str) else None,
        "start": start if type(start) in (int, float) and 0 <= start < float("inf") else None,
    }
    if data.get("exact_full_title") is True:
        metadata["exact_full_title"] = True
    # Keep the same per-Short evidence used by the queue preview. Do not
    # forward editing notes, source paths or transcripts into upload metadata.
    if isinstance(data.get("cuts"), list) and metadata["mode"] == "kill-montage":
        metadata["cuts"] = [
            {key: cut.get(key) for key in ("start", "end", "first_cue", "last_cue", "kill_cues")}
            for cut in data["cuts"] if isinstance(cut, dict)
        ]
    if isinstance(data.get("ranking"), dict):
        metadata["ranking"] = {key: data["ranking"].get(key)
                               for key in ("stage", "peak_seconds", "verified_damage")}
    if data.get("manual_short") is True:
        metadata["manual_short"] = True
    if isinstance(data.get("editorial"), dict) and data["editorial"].get("youtube_title"):
        metadata["editorial"] = {"youtube_title": data["editorial"]["youtube_title"]}
    if isinstance(data.get("scene_tag"), str):
        metadata["scene_tag"] = data["scene_tag"]
    for field in ("length", "lead_seconds", "first_hit_offset", "payoff_offset"):
        number = data.get(field)
        if type(number) in (int, float) and 0 <= number < float("inf"):
            metadata[field] = number
    for field in ("crop_mode", "opening_variant"):
        if isinstance(data.get(field), str):
            metadata[field] = data[field]
    if data.get("opening_experiment") is True:
        metadata["opening_experiment"] = True
    if data.get("manual_short") is True and isinstance(data.get("description"), str):
        metadata["manual_description"] = data["description"].strip()
    if isinstance(data.get("full_description"), str) and data["full_description"].strip():
        metadata["full_description"] = data["full_description"].strip()[:5000]
    full_title = data.get("full_title")
    if isinstance(full_title, str) and full_title.strip():
        metadata["full_title"] = full_title.strip()[:100]
    thumbnail_time = data.get("full_thumbnail_timestamp")
    if type(thumbnail_time) in (int, float) and 0 <= thumbnail_time < float("inf"):
        metadata["full_thumbnail_timestamp"] = thumbnail_time
    tags = data.get("tags")
    if isinstance(tags, list):
        metadata["tags"] = [
            tag.strip() for tag in tags
            if isinstance(tag, str) and tag.strip() and len(tag.encode("utf-8")) <= 45
        ][:8]
    return metadata


def set_video_title(video_id, title):
    """Change the published title without replacing the video's other metadata."""
    with _client() as youtube:
        videos = youtube.videos()
        items = videos.list(part="snippet", id=video_id).execute().get("items", [])
        if not items:
            raise LookupError(f"YouTube video unavailable: {video_id}")
        snippet = items[0]["snippet"]
        if snippet["title"] == title:
            return
        writable = ("categoryId", "description", "tags", "defaultLanguage", "defaultAudioLanguage")
        updated = {key: snippet[key] for key in writable if key in snippet}
        updated["title"] = title
        videos.update(part="snippet", body={"id": video_id, "snippet": updated}).execute()


def _full_title(source, title, game):
    if title and reel_metadata(source).get("exact_full_title"):
        return title[:100]
    return _clean_title(title or Path(source).stem, game)


def set_full_thumbnail(video_id, source, game, title, timestamp, work_dir):
    source = Path(source)
    directory = Path(work_dir) if work_dir else source.parent
    thumb_path = directory / f"youtube-{video_id}.jpg"
    if not thumb_path.is_file():
        build_thumbnail(source, game, thumb_path, title=_full_title(source, title, game), timestamp=timestamp)
    with _client() as youtube:
        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(thumb_path), mimetype="image/jpeg"),
        ).execute()


def ensure_playlist_video(youtube, video_id, playlist_name, privacy):
    playlist_id = get_or_create_playlist(youtube, title=playlist_name, privacy=privacy)
    existing = youtube.playlistItems().list(
        part="id", playlistId=playlist_id, videoId=video_id, maxResults=1,
    ).execute()
    if existing.get("items"):
        return
    youtube.playlistItems().insert(
        part="snippet",
        body={"snippet": {"playlistId": playlist_id,
                          "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
    ).execute()


def set_full_playlist(video_id, playlist_name, privacy):
    with _client() as youtube:
        ensure_playlist_video(youtube, video_id, playlist_name, privacy)


def gameplay_playlist(game, fallback):
    if not fallback:
        return fallback
    normalized = " ".join(re.sub(r"[-_]+", " ", (game or "").casefold()).split())
    return {"delta force": "Delta Force", "genshin impact": "Genshin Impact"}.get(normalized, fallback)


def full_video_status(privacy, publish_at=None):
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    if publish_at is not None:
        when = datetime.fromisoformat(publish_at)
        if when.tzinfo is None or when <= datetime.now(timezone.utc):
            raise ValueError("A future release time with timezone is required")
        status.update(privacyStatus="private", publishAt=when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
    return status


def upload_full_video(
    source_path,
    game,
    privacy="public",
    playlist_name="Recording",
    title=None,
    description=None,
    thumb_timestamp=None,
    work_dir=None,
    tags=None,
    on_uploaded=None,
    session_uri=None,
    save_session=None,
    defer_metadata=False,
    publish_at=None,
):
    """Upload a full recording via resumable API upload, set a generated thumbnail, and add to `playlist_name`."""
    source_path = Path(source_path)
    if playlist_name == "Recording":
        playlist_name = gameplay_playlist(game, playlist_name)
    full_title = _full_title(source_path, title, game)
    game_tag = "".join(ch for ch in game.title() if ch.isalnum())
    full_desc = description or (
        f"Full {game} gameplay recording.\n\n"
        f"Highlights and Shorts from this session are linked on the channel.\n"
        f"#{game_tag} #Gameplay #FullGameplay"
    )
    with _client() as youtube:
        media = MediaFileUpload(str(source_path), mimetype="video/mp4", chunksize=16 * 1024 * 1024, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body={
                "snippet": {
                    "title": full_title[:100], "description": full_desc[:5000], "categoryId": "20",
                    **({"tags": tags} if tags else {}),
                },
                "status": full_video_status(privacy, publish_at),
            },
            media_body=media,
        )
        last_pct = -1

        def report(percent):
            nonlocal last_pct
            if percent > last_pct and percent < 100:
                print(f"Full video upload: {percent}%", flush=True)
                last_pct = percent

        video_id = send_video(request, session_uri, save_session, report)
        print("Full video upload: 100% (YouTube accepted the video).", flush=True)
        if on_uploaded is not None:
            on_uploaded(video_id)

    if not defer_metadata:
        try:
            set_full_thumbnail(video_id, source_path, game, title or source_path.stem,
                               thumb_timestamp, work_dir)
        except Exception as exc:
            print(f"Thumbnail upload skipped ({exc})", file=sys.stderr, flush=True)
        if playlist_name:
            try:
                set_full_playlist(video_id, playlist_name, privacy)
            except Exception as exc:
                print(f"Playlist '{playlist_name}' insert skipped ({exc})", file=sys.stderr, flush=True)
    return video_id


def upload(reel, game, privacy, full_video_id=None, *, session_uri=None, save_session=None, state_dir=None):
    metadata = reel_metadata(reel)
    title = public_title(reel, game, metadata)
    desc = short_description(reel, game, metadata)
    content_modes.validate(vertical_renderer.probe(reel),content_modes.mode_for(game))
    publication_gate.claim(reel,"nightly",state=state_dir)
    if full_video_id:
        desc = f"Full gameplay: https://www.youtube.com/watch?v={full_video_id}\n\n{desc}"
    with _client() as youtube:
        media = MediaFileUpload(str(reel), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body={
                "snippet": {
                    "title": title[:100], "description": desc[:5000], "categoryId": "20",
                    **({"tags": metadata["tags"]} if metadata.get("tags") else {}),
                },
                "status": {"privacyStatus": privacy, **({"selfDeclaredMadeForKids": False}
                           if metadata.get("manual_description") else {})},
            },
            media_body=media,
        )
        return send_video(request, session_uri, save_session)


class DescriptionTooLong(ValueError):
    """Adding the link would truncate an existing description."""


def link_full_video_in_short(short_id, full_video_id):
    """Append the full gameplay URL to an already-uploaded Short's description."""
    url = f"https://www.youtube.com/watch?v={full_video_id}"
    with _client() as youtube:
        resp = youtube.videos().list(part="snippet", id=short_id).execute()
        items = resp.get("items") or []
        if not items:
            return False
        snippet = items[0]["snippet"]
        desc = snippet.get("description") or ""
        if url in desc:
            return True
        description = f"Full gameplay: {url}\n\n{desc}"
        if len(description.encode("utf-8")) > 5000:
            raise DescriptionTooLong("Review the Short description before adding the gameplay link")
        snippet["description"] = description
        youtube.videos().update(part="snippet", body={"id": short_id, "snippet": snippet}).execute()
        return True


if __name__ == "__main__":
    try:
        authorize()
    except Exception as exc:
        print(f"YouTube setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
