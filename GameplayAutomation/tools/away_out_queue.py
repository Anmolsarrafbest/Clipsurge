"""Publish finished Hindi co-op Shorts, only reviewed Path B renders, one per channel day."""
import argparse
from datetime import date, datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import random
import re
import subprocess
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "GameplayAutomation"))
from tools import channel_uploads, short_titles, youtube_upload, publication_gate, content_modes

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
    game = row.get("game", AWO)
    if row.get("title"):
        return short_titles.format_title(game, row["title"]) if row.get("status") == "queued" else row["title"]
    return short_titles.public_title(path, game)


def export_folder(row):
    game = row.get("game", AWO)
    slug = re.sub(r"[^A-Za-z0-9]+","-",game).strip("-")
    if not slug:
        raise ValueError("Game required")
    base = EXPORT.parents[2]/slug/"Shorts"
    return base / date.fromisoformat(row.get("export_date", EXPORT.name)).isoformat()


def random_morning_publish_at(base_day=None, *, rng=None):
    """Return (utc_iso_z, ist_label) for tomorrow at a random time in [09:00:00, 11:00:00] IST."""
    day_str = base_day or publication_gate.today()
    target_day = date.fromisoformat(day_str) + timedelta(days=1)
    gen = rng if rng is not None else random.SystemRandom()
    offset_sec = gen.randint(0, 7200)  # 0..2h inclusive -> 09:00:00..11:00:00 IST
    ist_dt = datetime(target_day.year, target_day.month, target_day.day, 9, 0, 0, tzinfo=publication_gate.IST) + timedelta(seconds=offset_sec)
    utc_dt = ist_dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), ist_dt.strftime("%Y-%m-%d %H:%M:%S IST")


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
        game = escape(row.get("game",AWO))
        length = f'{row["length"]:.1f}s' if "length" in row else ""
        links.append(f'<li><time>{row["date"]}</time><a href="{url}">{escape(title(path,row))}</a>'
                     f'<small>{game} · {length}</small></li>')
    page = QUEUE / "Shorts calendar.html"
    temp = page.with_suffix(".html.tmp")
    temp.write_text("""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hindi co-op Shorts</title><style>
body{font:17px/1.5 "Segoe UI",sans-serif;background:#10131e;color:white;margin:5vh auto;padding:0 5%;max-width:1020px}
small{display:block;color:#9dacc8;padding:5px 0 0 139px}h1{font-size:2rem}ul{list-style:none;padding:0}li{padding:14px 0;border-top:1px solid #343e50}
time{display:inline-block;color:#65ecff;width:135px;font-variant-numeric:tabular-nums}
a{color:#fffaf2;text-decoration:none}a:hover,a:focus{color:#ceff46;text-decoration:underline}
@media(max-width:760px){time{display:block}}</style><h1>Hindi co-op Shorts</h1>"""
                    + f"<p>{len(links)} queued &middot; Scheduled 9&ndash;11 AM IST (uploaded in 6:25 PM run) &middot; Select a YouTube title to play the Short.</p><ul>"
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
    used = {r["date"] for r in rows.values() if r.get("date") and r["status"] in ("queued","uploading")}
    if used:
        day = max(day, date.fromisoformat(max(used))+timedelta(days=1))
    return day.isoformat()


def park_legacy(rows):
    """Move old edits once, retaining review files and original fingerprints."""
    for name,row in rows.items():
        if row.get("status")!="held-legacy":
            continue
        file = queued_file(name,row)
        dest = export_folder(row)/"Held"/name
        if dest.resolve()!=dest or file.resolve()!=file:
            raise ValueError("Unexpected redirect")
        if file.exists():
            stat = file.stat()
            if row.get("intro_version")!=[stat.st_size,stat.st_mtime_ns]:
                raise ValueError(f"File changed since review: {name}")
            move_once(file,dest)
        elif not dest.is_file():
            raise FileNotFoundError(name)
    save(rows)


def schedule(file, game, hook, description, day, videos):
    """Admit only an explicitly reviewed render. Keep every previous identity."""
    rows = json.loads(STATE.read_text("utf8"))
    name = file.name
    if not short_titles.HINDI.search(hook):
        raise ValueError("Supply a scene-specific Hinglish hook")
    old = rows.get(name,{})
    if (name in EXCLUDED or name in UPLOADED or old.get("status") not in (None,"held-legacy")
            or not re.fullmatch(r"\d{2,}-[a-zA-Z0-9-]+\.mp4",name) or file.resolve()!=file.absolute()):
        raise ValueError(f"Not eligible: {name}")
    if day<publication_gate.today() or day in publication_gate.reserved(STATE.parent):
        raise ValueError(f"Day unavailable: {day}")
    if any(r.get("uploaded_on")==day for r in rows.values()):
        raise ValueError("Already uploaded")
    prior = []
    if old:
        held = export_folder(old)/"Held"/name
        prior.append(dict(title=old["title"],size=held.stat().st_size,duration=float(probe(held)["format"]["duration"])))
        if old.get("intro_original"):
            prior.append(dict(old["intro_original"],title=old["title"]))
    length = content_modes.validate(probe(file),content_modes.COOP)
    row = dict(status="queued",game=game,date=day,export_date=publication_gate.today(),
               title=short_titles.format_title(game,hook),length=length,
               description=short_titles.short_description(file,game,{"description":description}),
               prior_edits=prior,approved_sha256=publication_gate.digest(file))
    if any(r.get("approved_sha256")==row["approved_sha256"] for r in rows.values()):
        raise ValueError("Duplicate fingerprint")
    if (channel_uploads.match(videos,file,row["title"],probe) or
            any(channel_uploads.match(videos,file,r["title"],probe,original=r) for r in prior)):
        raise ValueError("Existing or possible channel upload")
    dest = queued_file(name,row)
    if dest.resolve()!=dest:
        raise ValueError("Unexpected redirect")
    move_once(file,dest)
    rows[name]=row
    try:
        save(rows)
    except Exception:
        if json.loads(STATE.read_text("utf8")).get(name)!=row:
            move_once(dest,file)
        raise


def approved(file,row):
    if not row.get("approved_sha256") or not file.is_file() or file.resolve()!=file:
        return False
    try:
        content_modes.validate(probe(file),content_modes.COOP)
        return publication_gate.digest(file)==row["approved_sha256"]
    except (OSError,KeyError,ValueError,StopIteration,subprocess.SubprocessError):
        return False


def prepare():
    rows = json.loads(STATE.read_text("utf8"))
    with youtube_upload._client() as api:
        videos = channel_uploads.fetch(api)
    # Never auto-discover unreviewed numbered MP4s. Only explicit approvals
    # bind a reviewed edit to its exact content hash.
    for name,row in rows.items():
        if row["status"] == "uploading":
            row["status"] = "needs-review"
        if row["status"] != "queued":
            continue
        file = queued_file(name,row)
        if name in EXCLUDED or name in UPLOADED or not approved(file,row):
            row["status"]="needs-review"
            continue
        row["title"] = title(file,row)
        row["description"] = short_titles.short_description(file,row.get("game",AWO),row,coop=True)
        match = channel_uploads.match(videos,file,row["title"],probe)
        for version in row.get("prior_edits",[]):
            if not match:
                match = channel_uploads.match(videos,file,version["title"],probe,original=version)
        if match:
            row.update(status="uploaded" if match[2] else "possible-duplicate",
                       youtube_id=match[0],evidence=match[1])
            save(rows)
            archive(name,row)
    save(rows)
    return rows


def run(*, schedule_morning=True):
    rows = prepare()
    today = publication_gate.today()
    due = [queued_file(name, row) for name, row in rows.items()
           if row.get("status") == "queued" and not row.get("intro_error") and row["date"] <= today]
    due.sort(key=lambda file: (rows[file.name]["date"],
                               STORY_ORDER.get(file.name[:3], int(file.name[:2]))))
    uploaded_today = sum(row.get("status") == "uploaded" and row.get("uploaded_on") == today
                         for row in rows.values())
    for file in due[:max(0, 1 - uploaded_today)]:
        row = rows[file.name]
        try:
            publication_gate.claim(file,"coop",STATE.parent)
        except publication_gate.Held as exc:
            print(exc)
            return
        row["status"] = "uploading"
        save(rows)
        if schedule_morning:
            publish_at_utc, publish_at_ist = random_morning_publish_at(today)
            status_body = {
                "privacyStatus": "private",
                "publishAt": publish_at_utc,
                "selfDeclaredMadeForKids": False,
            }
        else:
            publish_at_utc, publish_at_ist = None, None
            status_body = {"privacyStatus": "public", "selfDeclaredMadeForKids": False}
        try:
            with youtube_upload._client() as api:
                media = youtube_upload.MediaFileUpload(str(file), mimetype="video/mp4",
                                                       chunksize=8 * 1024 * 1024, resumable=True)
                request = api.videos().insert(
                    part="snippet,status",
                    body={"snippet": {"title": title(file, row),
                                      "description": row["description"],
                                      "categoryId": "20"},
                          "status": status_body},
                    media_body=media)
                try:
                    video_id = youtube_upload.send_video(request, None, None)
                finally:
                    media.stream().close()
            update = dict(status="uploaded", youtube_id=video_id, uploaded_on=today)
            if publish_at_utc:
                update.update(publish_at=publish_at_utc, publish_at_ist=publish_at_ist)
                print(file.name, f"scheduled {publish_at_ist} | https://www.youtube.com/shorts/{video_id}", flush=True)
            else:
                print(file.name, "https://www.youtube.com/shorts/" + video_id, flush=True)
            row.update(**update)
        except Exception:
            row["status"] = "needs-review"
            save(rows)
            raise
        save(rows)
        archive(file.name, row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--publish-now", action="store_true",
                        help="Publish immediately instead of scheduling tomorrow 9-11 AM IST")
    parser.add_argument("--schedule-reviewed",type=Path,metavar="MP4")
    parser.add_argument("--story",type=Path,metavar="JSON")
    args = parser.parse_args()
    if args.schedule_reviewed or args.story:
        if not args.story or not args.schedule_reviewed or args.prepare_only:
            parser.error("Provide the reviewed MP4 and its story together")
        story = json.loads(args.story.read_text("utf8"))
        if story.get("reviewed") is not True or story["file"]!=args.schedule_reviewed.name:
            parser.error("Review and match the story first")
        rows = json.loads(STATE.read_text("utf8"))
        day = next_day(rows,story["game"],date.fromisoformat(publication_gate.today()))
        with youtube_upload._client() as api:
            videos = channel_uploads.fetch(api)
        schedule(args.schedule_reviewed.resolve(),story["game"],story["title"],story.get("description",""),day,videos)
    elif args.prepare_only:
        prepare()
    else:
        run(schedule_morning=not args.publish_now)
