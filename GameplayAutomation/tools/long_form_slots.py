"""Single IST upload per day across highlights, priority uploads and story edits."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

if __package__:
    from . import channel_uploads
else:
    import channel_uploads

IST = timezone(timedelta(hours=5, minutes=30))


def today():
    return datetime.now(IST).date()


def release_day(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(IST).date()


def releases(videos):
    for video in videos.values():
        duration = channel_uploads.seconds(video["contentDetails"]["duration"])
        if duration is not None and duration <= 180:
            continue
        status = video["status"]
        when = status.get("publishAt")
        if not when and status.get("privacyStatus") == "public":
            when = video["snippet"]["publishedAt"]
        if when:
            yield release_day(when), video["snippet"]["title"]


def reserved(state_dir):
    path = Path(state_dir) / "long-form-slots.sqlite"
    if not path.exists():
        return set()
    with closing(sqlite3.connect(path)) as db:
        return {row[0] for row in db.execute("SELECT release FROM uploads")}


def _ensure_schema(db):
    info = db.execute("PRAGMA table_info(uploads)").fetchall()
    if not info:
        db.execute("CREATE TABLE uploads(release TEXT PRIMARY KEY, day TEXT NOT NULL, file TEXT NOT NULL)")
        return
    # Migrate legacy table where `day` was PRIMARY KEY (1 upload/day cap) -> `release` PRIMARY KEY.
    pk_cols = [row[1] for row in info if row[5]]
    if pk_cols != ["release"]:
        db.execute("ALTER TABLE uploads RENAME TO uploads_legacy")
        db.execute("CREATE TABLE uploads(release TEXT PRIMARY KEY, day TEXT NOT NULL, file TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO uploads(release, day, file) SELECT release, day, file FROM uploads_legacy")
        db.execute("DROP TABLE uploads_legacy")


def claim(state_dir, source, videos, release=None, *, previous_uploads=0):
    """Reserve a unique release date before network I/O (allows multiple uploads/evening)."""
    day = today()
    target = release_day(release) if release else day
    if target in {d for d, _ in releases(videos)}:
        return False
    with closing(sqlite3.connect(Path(state_dir) / "long-form-slots.sqlite", timeout=15)) as db, db:
        _ensure_schema(db)
        result = db.execute("INSERT OR IGNORE INTO uploads(release, day, file) VALUES(?,?,?)",
                            (target.isoformat(), day.isoformat(), Path(source).name))
        return result.rowcount == 1
