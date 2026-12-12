"""Dedicated OAuth and upload for GameplayAutomation."""
import json
import re
import socket
import subprocess
import sys
from pathlib import Path

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import HttpRequest, MediaFileUpload
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from httplib2 import Http, ServerNotFoundError
from google_auth_httplib2 import AuthorizedHttp

ROOT = Path(__file__).resolve().parent
SECRETS = ROOT / "youtube-secrets"
TOKEN = SECRETS / "token.json"
CLIENT = SECRETS / "desktop-client.json"
SCOPES = ["https://www.googleapis.com/auth/youtube"]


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
    auth = Credentials.from_authorized_user_file(str(TOKEN))
    return build("youtube", "v3", http=AuthorizedHttp(auth, http=Http(timeout=60)), cache_discovery=False)


def upload_failure(error, has_session):
    """Classify failures where retrying cannot create another video."""
    if isinstance(error, (socket.gaierror, ServerNotFoundError, ConnectionRefusedError, RefreshError)):
        return "retry"
    if isinstance(error, HttpError):
        status = error.resp.status
        reason = str(getattr(error, "error_details", None) or error.reason)
        if status in (401, 429) or any(code in reason for code in
                                      ("quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded", "rateLimitExceeded")):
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
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not tmp_png.is_file():
        # Fallback near start if timestamp was beyond video length
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", "2", "-i", str(source_path),
             "-frames:v", "1", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
             str(tmp_png)],
            check=True, capture_output=True,
        )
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
):
    """Upload a full recording via resumable API upload, set a generated thumbnail, and add to `playlist_name`."""
    source_path = Path(source_path)
    full_title = _clean_title(title or source_path.stem, game)
    game_tag = "".join(ch for ch in game.title() if ch.isalnum())
    full_desc = description or (
        f"Full {game} gameplay recording.\n\n"
        f"Highlights and Shorts from this session are linked on the channel.\n"
        f"#{game_tag} #Gameplay #FullGameplay"
    )
    thumb_dir = Path(work_dir) if work_dir else source_path.parent
    thumb_path = None
    try:
        thumb_path = build_thumbnail(source_path, game, thumb_dir / f"{source_path.stem}.thumb.jpg", title=full_title, timestamp=thumb_timestamp)
    except Exception as exc:
        print(f"Thumbnail generation skipped ({exc})", file=sys.stderr, flush=True)

    with _client() as youtube:
        media = MediaFileUpload(str(source_path), mimetype="video/mp4", chunksize=16 * 1024 * 1024, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body={
                "snippet": {
                    "title": full_title[:100], "description": full_desc[:5000], "categoryId": "20",
                    **({"tags": tags} if tags else {}),
                },
                "status": {"privacyStatus": privacy},
            },
            media_body=media,
        )
        last_pct = -10

        def report(percent):
            nonlocal last_pct
            if percent >= last_pct + 10:
                print(f"Full video upload: {percent}%", flush=True)
                last_pct = percent

        video_id = send_video(request, session_uri, save_session, report)
        if on_uploaded is not None:
            on_uploaded(video_id)

        if thumb_path and thumb_path.is_file():
            try:
                youtube.thumbnails().set(
                    videoId=video_id,
                    media_body=MediaFileUpload(str(thumb_path), mimetype="image/jpeg"),
                ).execute()
            except Exception as exc:
                print(f"Thumbnail upload skipped ({exc})", file=sys.stderr, flush=True)

        if playlist_name:
            try:
                pl_id = get_or_create_playlist(youtube, title=playlist_name, privacy=privacy)
                youtube.playlistItems().insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "playlistId": pl_id,
                            "resourceId": {"kind": "youtube#video", "videoId": video_id},
                        }
                    },
                ).execute()
            except Exception as exc:
                print(f"Playlist '{playlist_name}' insert skipped ({exc})", file=sys.stderr, flush=True)
        return video_id


def upload(reel, game, privacy, full_video_id=None, *, session_uri=None, save_session=None):
    metadata_path = Path(reel).parent / "source.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
    game_tag = "".join(character for character in game.title() if character.isalnum())
    title = metadata.get("title") or f"{game} highlights"
    desc = f"#{game_tag} #GamingHighlights #Shorts"
    if full_video_id:
        desc = f"Full gameplay: https://www.youtube.com/watch?v={full_video_id}\n\n{desc}"
    with _client() as youtube:
        media = MediaFileUpload(str(reel), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body={
                "snippet": {"title": title[:100], "description": desc[:5000], "categoryId": "20"},
                "status": {"privacyStatus": privacy},
            },
            media_body=media,
        )
        return send_video(request, session_uri, save_session)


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
        snippet["description"] = (f"Full gameplay: {url}\n\n{desc}")[:5000]
        youtube.videos().update(part="snippet", body={"id": short_id, "snippet": snippet}).execute()
        return True


if __name__ == "__main__":
    try:
        authorize()
    except Exception as exc:
        print(f"YouTube setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
