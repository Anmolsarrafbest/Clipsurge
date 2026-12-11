"""Dedicated OAuth and upload for GameplayAutomation."""
import json
import sys
from pathlib import Path

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent
SECRETS = ROOT/"youtube-secrets"
TOKEN = SECRETS/"token.json"
CLIENT = SECRETS/"desktop-client.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def ready():
    return TOKEN.is_file()


def authorize():
    client = json.loads(CLIENT.read_text(encoding="utf-8-sig"))
    if "installed" not in client:
        raise ValueError("Use a Desktop app OAuth client JSON.")
    flow = InstalledAppFlow.from_client_config(client, SCOPES)
    credentials = flow.run_local_server(host="127.0.0.1",port=0,prompt="consent")
    if not credentials.refresh_token:
        raise RuntimeError("Google did not grant an offline refresh token.")
    temporary = TOKEN.with_suffix(".tmp")
    temporary.write_text(credentials.to_json(),encoding="utf-8")
    temporary.replace(TOKEN)
    print("YouTube connected for GameplayAutomation.")


def upload(reel, game, privacy):
    metadata_path = Path(reel).parent / "source.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
    game_tag = "".join(character for character in game.title() if character.isalnum())
    title = metadata.get("title") or f"{game} highlights"
    auth = Credentials.from_authorized_user_file(str(TOKEN),SCOPES)
    with build("youtube","v3",credentials=auth,cache_discovery=False) as youtube:
        media = MediaFileUpload(str(reel),mimetype="video/mp4",chunksize=8*1024*1024,resumable=True)
        request = youtube.videos().insert(part="snippet,status",body={
            "snippet":{"title":title[:100],"description":f"#{game_tag} #GamingHighlights #Shorts","categoryId":"20"},
            "status":{"privacyStatus":privacy}
        },media_body=media)
        response = None
        while response is None:
            _,response = request.next_chunk(num_retries=3)
        return response["id"]


if __name__ == "__main__":
    try:
        authorize()
    except Exception as exc:
        print(f"YouTube setup failed: {exc}",file=sys.stderr)
        sys.exit(1)
