# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""YouTube Shorts upload via the official Data API (OAuth, your own Google project).
Put your OAuth client file at secrets/client_secret.json (Desktop app type)."""
import json
import re
from pathlib import Path
from .config import ROOT

import os
SECRETS = (Path(os.environ["CLIPSURGE_DATA"]) / "secrets") if os.environ.get("CLIPSURGE_DATA") else (ROOT / "secrets")
CLIENT = SECRETS / "client_secret.json"
TOKEN = SECRETS / "youtube_token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
READ = "https://www.googleapis.com/auth/youtube.readonly"

DEFAULT = Path(__file__).resolve().parent / "default_client.json"   # optional: a client shipped with the app

def _client_path():
    return CLIENT if CLIENT.exists() else (DEFAULT if DEFAULT.exists() else None)

def state():
    return {"client_file": _client_path() is not None, "connected": TOKEN.exists(),
            "bundled": (not CLIENT.exists()) and DEFAULT.exists(), "stats": can_read()}

def _granted():
    try: return set(json.loads(TOKEN.read_text("utf-8")).get("scopes") or [])
    except Exception: return set()

def can_read():
    """True when the saved sign in may read video statistics (older sign ins only had upload permission)."""
    return TOKEN.exists() and READ in _granted()

def save_client(text=None, client_id=None, client_secret=None):
    """Store the Google OAuth client from the downloaded JSON, or from a pasted client id + secret."""
    import json
    if text and text.strip():
        try: data = json.loads(text)
        except Exception: raise ValueError("That is not a JSON file. Use the file Google lets you download for the OAuth client.")
        kind = "installed" if "installed" in data else ("web" if "web" in data else None)
        if not kind or not data[kind].get("client_id") or not data[kind].get("client_secret"):
            raise ValueError("This file has no client id or secret. Make sure you created an OAuth client of type Desktop app.")
        if kind == "web":
            raise ValueError("This client is the Web type. Create a new OAuth client and choose Desktop app.")
    else:
        cid, sec = (client_id or "").strip(), (client_secret or "").strip()
        if not cid or not sec: raise ValueError("Paste both the client id and the client secret.")
        if not cid.endswith(".apps.googleusercontent.com"): raise ValueError("The client id should end with .apps.googleusercontent.com")
        data = {"installed": {"client_id": cid, "client_secret": sec, "project_id": "clipsurge",
                              "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
                              "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
                              "redirect_uris": ["http://localhost"]}}
    SECRETS.mkdir(exist_ok=True)
    CLIENT.write_text(json.dumps(data, indent=1), "utf-8")
    TOKEN.unlink(missing_ok=True)       # a new client needs a new sign-in

def disconnect(forget_client=False):
    """Cancel Clipsurge's access at Google (best effort, needs internet), then delete the sign-in from this computer."""
    try:
        t = json.loads(TOKEN.read_text("utf-8")) if TOKEN.exists() else {}
        tok = t.get("refresh_token") or t.get("token")
        if tok:
            import urllib.request, urllib.parse
            urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/revoke",
                data=urllib.parse.urlencode({"token": tok}).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"}), timeout=10)
    except Exception: pass
    TOKEN.unlink(missing_ok=True)
    if forget_client: CLIENT.unlink(missing_ok=True)

def _creds():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    c = Credentials.from_authorized_user_file(str(TOKEN), sorted(_granted()) or SCOPES)   # refresh with what was granted, not more
    if c.expired and c.refresh_token:
        c.refresh(Request()); TOKEN.write_text(c.to_json())
    return c

def connect():
    """Opens the browser once so the user can sign in. Passwords never touch this app."""
    cp = _client_path()
    if cp is None:
        raise FileNotFoundError("Add your Google client first (step 2).")
    from google_auth_oauthlib.flow import InstalledAppFlow
    c = InstalledAppFlow.from_client_secrets_file(str(cp), SCOPES).run_local_server(
        port=0, timeout_seconds=240, authorization_prompt_message="", success_message="Signed in. You can close this tab and go back to Clipsurge.")
    SECRETS.mkdir(exist_ok=True); TOKEN.write_text(c.to_json())

_DELTA_CUE = re.compile(
    r"\b(?:delta\s*force|warfare|operations?|extraction|extract(?:ing|ed)?|zero\s+dam|layali\s+grove|brakkesh|space\s+city)\b",
    re.I,
)
_COOP_CUE = re.compile(r"\b(?:a\s*way\s*out|awayout|far\s*cry\s*5|farcry5)\b", re.I)


def infer_game(title="", description="", tags=None, path=None, explicit_game=None):
    from GameplayAutomation.tools import short_titles
    if explicit_game and str(explicit_game).strip():
        return short_titles.game_tag(str(explicit_game).strip())
    stem = Path(path).stem if path else ""
    cue = " ".join([str(title or ""), str(description or ""), *(str(t) for t in (tags or ())), stem])
    compact = re.sub("[^a-z0-9]", "", cue.lower())
    for key, tag in short_titles.GAME_TAGS.items():
        if key in compact:
            return tag
    if _DELTA_CUE.search(cue):
        return "DeltaForce"
    return "Gameplay"


def short_copy(title, description, tags, *, path=None, game=None):
    from GameplayAutomation.tools import short_titles
    resolved_game = infer_game(title, description, tags, path=path, explicit_game=game)
    hook = short_titles.public_title(path or "clip.mp4", resolved_game, {"title": title})
    return hook, short_titles.short_description("", resolved_game, {"description": description})


def upload(path, title, description="", tags=None, privacy="private", prog=None, *, game=None):
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    yt = build("youtube", "v3", credentials=_creds())
    resolved_game = infer_game(title, description, tags, path=path, explicit_game=game)
    title, description = short_copy(title, description, tags, path=path, game=resolved_game)
    from GameplayAutomation.tools import content_modes, publication_gate, vertical_renderer
    info = vertical_renderer.probe(path)
    is_coop = resolved_game in {"AWayOut", "FarCry5"} or bool(_COOP_CUE.search(f"{description} {' '.join(tags or ())}"))
    mode = content_modes.COOP if is_coop else content_modes.SOLO
    content_modes.validate(info,mode)
    publication_gate.claim(path,"desktop")
    body = {"snippet": {"title": title,
                        "description": description, "tags": [t.lstrip("#") for t in (tags or [])],
                        "categoryId": "22"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(path), resumable=True, chunksize=1024 * 1024))
    resp = None
    while resp is None:
        st, resp = req.next_chunk()
        if st and prog: prog(st.progress())
    return f"https://youtube.com/shorts/{resp['id']}"

def channel_stats():
    """Whole-channel totals straight from YouTube: the numbers shown on the channel."""
    from googleapiclient.discovery import build
    yt = build("youtube", "v3", credentials=_creds())
    it = (yt.channels().list(part="statistics,snippet", mine=True).execute().get("items") or [None])[0]
    if not it: return None
    s = it["statistics"]
    return {"name": it["snippet"]["title"], "views": int(s.get("viewCount", 0)), "videos": int(s.get("videoCount", 0)),
            "subs": None if s.get("hiddenSubscriberCount") else int(s.get("subscriberCount", 0))}

def videos_stats(ids):
    """{video_id: {views, likes, comments, privacy, published}} for videos on the signed in channel (needs read permission)."""
    from googleapiclient.discovery import build
    yt = build("youtube", "v3", credentials=_creds())
    out = {}
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="statistics,status,snippet", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            s = it.get("statistics", {})
            out[it["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                             "comments": int(s.get("commentCount", 0)), "privacy": it.get("status", {}).get("privacyStatus"),
                             "published": it.get("snippet", {}).get("publishedAt")}
    return out
