"""Publish finished Hindi co-op Shorts, at most two per local day across both games."""
import argparse
from datetime import date, timedelta
from html import escape
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "GameplayAutomation"))
from tools import channel_uploads, funny_intro, short_titles, youtube_upload

# Keep channel IDs, review exclusions and release preferences local.
SETTINGS = ROOT / "GameplayAutomation/state/coop-settings.json"
_local = json.loads(SETTINGS.read_text("utf-8")) if SETTINGS.exists() else {}
_export_date = date.fromisoformat(_local.get("export_date", date.today().isoformat()))
EXPORT = ROOT / "exports/A-Way-Out/Shorts" / _export_date.isoformat()
QUEUE = ROOT / "exports/Queued Videos"
STATE = ROOT / "GameplayAutomation/state/away-out-queue.json"
START = date.fromisoformat(_local.get("start", date.today().isoformat()))
UPLOADED = _local.get("uploaded", {})
EXCLUDED = set(_local.get("excluded", []))
STORY_ORDER = _local.get("story_order", {})
AWO = "A Way Out"
FAR_CRY = "Far Cry 5"


def title(path, row=None):
    if row is None:
        row = json.loads(STATE.read_text("utf-8")).get(path.name, {}) if STATE.exists() else {}
    return row.get("title") or short_titles.public_title(path, row.get("game", AWO))


def export_folder(row):
    game = row.get("game", AWO)
    base = {AWO: EXPORT.parent, FAR_CRY: EXPORT.parents[2] / "Far-Cry-5" / "Shorts"}[game]
    return base / date.fromisoformat(row.get("export_date", EXPORT.name)).isoformat()


def write_calendar(rows):
    if QUEUE.resolve() != QUEUE:
        raise ValueError("Unexpected queue folder")
    QUEUE.mkdir(exist_ok=True, parents=True)
    links = []
    for name, row in sorted(rows.items(), key=lambda item: (item[1].get("date", ""), item[0])):
        if row["status"] != "queued":
            continue
        path = queued_file(name, row)
        url = quote(path.relative_to(QUEUE).as_posix())
        links.append(f'<li><time>{row["date"]}</time><a href="{url}">{escape(title(path, row))}</a></li>')
    page = QUEUE / "Shorts calendar.html"
    temp = page.with_suffix(".html.tmp")
    temp.write_text("""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hindi co-op Shorts</title><style>
body{font:17px/1.5 "Segoe UI",sans-serif;background:#10131e;color:white;margin:5vh auto;padding:0 5%;max-width:1020px}
h1{font-size:2rem}ul{list-style:none;padding:0}li{padding:14px 0;border-top:1px solid #343e50}
time{display:inline-block;color:#65ecff;width:135px;font-variant-numeric:tabular-nums}
a{color:#fffaf2;text-decoration:none}a:hover,a:focus{color:#ceff46;text-decoration:underline}
@media(max-width:760px){time{display:block}}</style><h1>Hindi co-op Shorts</h1>"""
                    + f"<p>{len(links)} queued &middot; Select a YouTube title to play the Short.</p><ul>"
                    + "".join(links) + "</ul></html>", encoding="utf-8")
    temp.replace(page)


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
    ]))


def save(rows):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    temporary.replace(STATE)
    try:
        write_calendar(rows)
    except OSError as exc:
        print(f"Could not refresh the Shorts calendar ({type(exc).__name__})", file=sys.stderr)


def queued_file(name, row):
    if Path(name).name != name or not name.endswith(".mp4"):
        raise ValueError("Invalid Short filename")
    return QUEUE / date.fromisoformat(row["date"]).isoformat() / name


def move_once(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    source.rename(destination)


def archive(name, row):
    source = queued_file(name, row)
    if source.is_file():
        destination = export_folder(row) / name
        move_once(source, destination)
        playlist = EXPORT / "Play new Shorts.m3u8"
        if playlist.is_file():
            entries = playlist.read_text(encoding="utf-8-sig").splitlines()
            if str(source) in entries:
                entries = [str(destination) if line == str(source) else line for line in entries]
                playlist.write_text("\n".join(entries) + "\n", encoding="utf-8")


def next_day(rows, game, today):
    day = max(START, today + timedelta(days=1))
    dates = [r["date"] for r in rows.values() if r.get("date") and r["status"] in ("queued", "uploading")]
    # Preserve the existing series order. New Far Cry episodes can share open days.
    if game == AWO and dates:
        day = max(day, date.fromisoformat(max(dates)))
    while dates.count(day.isoformat()) >= 2:
        day += timedelta(days=1)
    return day.isoformat()


def finished_shorts(game):
    # Only numbered final exports directly inside a generation date folder.
    # Analysis, review renders, raw recordings and alternate cuts stay out.
    base = export_folder({"game": game}).parent
    for file in sorted(base.glob("????-??-??/[0-9][0-9]*-*.mp4")):
        if not re.fullmatch(r"\d{2,}-[A-Za-z0-9][A-Za-z0-9-]*", file.stem):
            continue
        if re.search(r"\b(preview|draft|test|review|raw|rejected|backup|alt)\b", file.stem, re.I):
            continue
        try:
            date.fromisoformat(file.parent.name)
        except ValueError:
            continue
        if file.is_file() and file.resolve() == file:
            yield file


def eligible(file):
    try:
        info = probe(file)
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        return (video["height"] > video["width"] and 0 < float(info["format"]["duration"]) <= 180
                and any(s["codec_type"] == "audio" for s in info["streams"]))
    except (subprocess.CalledProcessError, KeyError, StopIteration, ValueError):
        return False


def prepare():
    rows = json.loads(STATE.read_text(encoding="utf-8"))

    with youtube_upload._client() as api:
        videos = channel_uploads.fetch(api)
    for game in (AWO, FAR_CRY):
        for file in finished_shorts(game):
            if file.name in rows or file.name in EXCLUDED or file.name in UPLOADED or not eligible(file):
                continue
            row = {"game": game, "export_date": file.parent.name, "status": "queued"}
            row["title"] = title(file, row)
            match = channel_uploads.match(videos, file, row["title"], probe)
            if match:
                row.update(status="uploaded" if match[2] else "possible-duplicate",
                           youtube_id=match[0], evidence=match[1])
            else:
                row["date"] = next_day(rows, game, date.today())
            rows[file.name] = row
            save(rows)
    for name, row in rows.items():
        if not row.get("date") or name in EXCLUDED or name in UPLOADED:
            continue
        if row["status"] not in ("queued", "uploading", "missing"):
            continue
        file = queued_file(name, row)
        original = export_folder(row) / name
        if not file.exists() and original.is_file() and original.resolve() == original:
            move_once(original, file)
        if not file.is_file() or file.resolve() != file:
            row["status"] = "missing" if row["status"] != "uploading" else "needs-review"
            continue
        row["title"] = title(file, row)
        match = channel_uploads.match(videos, file, row["title"], probe)
        version = file.stat()
        known_intro = row.get("intro_version") == [version.st_size, version.st_mtime_ns]
        if not match and known_intro and row.get("intro_original"):
            match = channel_uploads.match(videos, file, row["title"], probe,
                                          original=row["intro_original"])
        if match:
            row.update(status="uploaded" if match[2] else "possible-duplicate",
                       youtube_id=match[0], evidence=match[1])
        elif row["status"] == "uploading":
            row["status"] = "needs-review"
        else:
            row["status"] = "queued"
            try:
                prepare_opening(file, row)
            except (OSError, ValueError, TypeError, KeyError, StopIteration, subprocess.SubprocessError) as exc:
                row["intro_error"] = type(exc).__name__
                print(f"Holding {file.name} for opening review: {exc}", file=sys.stderr)
            else:
                row.pop("intro_error", None)
                # A previously styled export may have been queued for the first time.
                if not known_intro and row.get("intro_original"):
                    prior = channel_uploads.match(videos, file, row["title"], probe,
                                                  original=row["intro_original"])
                    if prior:
                        row.update(status="uploaded" if prior[2] else "possible-duplicate",
                                   youtube_id=prior[0], evidence=prior[1])
        if row["status"] != "queued":
            save(rows)
            archive(name, row)
    save(rows)
    return rows


def prepare_opening(file, row):
    if not funny_intro.EFFECT.exists() and not _local.get("rainbow_intros"):
        return
    stat = file.stat()
    if row.get("intro_version") == [stat.st_size, stat.st_mtime_ns]:
        return
    cue = row.get("hook_start", _local.get("hook_starts", {}).get(file.name))
    funny_intro.style(file, cue)
    comment = probe(file)["format"]["tags"]["comment"]
    mark, _, duration, size = comment.split()
    if mark != funny_intro.MARK:
        raise ValueError("Missing intro marker")
    row["intro_original"] = {"duration": float(duration), "size": int(size)}
    stat = file.stat()
    row["intro_version"] = [stat.st_size, stat.st_mtime_ns]


def run():
    rows = prepare()
    today = date.today().isoformat()
    due = [queued_file(name, row) for name, row in rows.items()
           if row.get("status") == "queued" and not row.get("intro_error") and row["date"] <= today]
    due.sort(key=lambda file: (rows[file.name]["date"],
                               STORY_ORDER.get(file.name[:3], int(file.name[:2]))))
    uploaded_today = sum(row.get("status") == "uploaded" and row.get("uploaded_on") == today
                         for row in rows.values())
    for file in due[:max(0, 2 - uploaded_today)]:
        row = rows[file.name]
        row["status"] = "uploading"
        save(rows)
        try:
            with youtube_upload._client() as api:
                media = youtube_upload.MediaFileUpload(str(file), mimetype="video/mp4",
                                                       chunksize=8 * 1024 * 1024, resumable=True)
                request = api.videos().insert(
                    part="snippet,status",
                    body={"snippet": {"title": title(file, row),
                                      "description": f"{row.get('game', AWO)} mein doston ke saath masti! "
                                                     f"#{short_titles.game_tag(row.get('game', AWO))} #HindiGaming #Shorts",
                                      "categoryId": "20"},
                          "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}},
                    media_body=media)
                try:
                    video_id = youtube_upload.send_video(request, None, None)
                finally:
                    media.stream().close()
            row.update(status="uploaded", youtube_id=video_id, uploaded_on=today)
            print(file.name, "https://www.youtube.com/shorts/" + video_id, flush=True)
        except Exception:
            row["status"] = "needs-review"
            save(rows)
            raise
        save(rows)
        archive(file.name, row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if args.prepare_only:
        prepare()
    else:
        run()
