"""Transactional storage for the nightly gameplay upload ledger."""
from contextlib import closing, contextmanager
import json
import sqlite3


LEDGER_FILENAME = "processed.sqlite"
LEGACY_FILENAME = "processed.json"
SCHEMA_VERSION = 1


def _write_snapshot(db, state):
    rows = [
        (key, position, json.dumps(record, separators=(",", ":")))
        for position, (key, record) in enumerate(state.items()) if key != "_meta"
    ]
    deleted = {key for (key,) in db.execute("SELECT record_key FROM upload_records")} - state.keys()
    db.executemany("DELETE FROM upload_records WHERE record_key = ?", ((key,) for key in deleted))
    db.executemany(
        """INSERT INTO upload_records (record_key, position, payload) VALUES (?, ?, ?)
           ON CONFLICT(record_key) DO UPDATE SET position = excluded.position, payload = excluded.payload
           WHERE upload_records.position <> excluded.position OR upload_records.payload <> excluded.payload""",
        rows,
    )

    metadata = state.get("_meta", {})
    deleted = {name for (name,) in db.execute("SELECT name FROM ledger_metadata")} - metadata.keys()
    db.executemany("DELETE FROM ledger_metadata WHERE name = ?", ((name,) for name in deleted))
    db.executemany(
        """INSERT INTO ledger_metadata (name, value) VALUES (?, ?)
           ON CONFLICT(name) DO UPDATE SET value = excluded.value
           WHERE ledger_metadata.value <> excluded.value""",
        ((name, json.dumps(value, separators=(",", ":"))) for name, value in metadata.items()),
    )


def _initialize(db, path):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version != 0:
        raise RuntimeError(f"Unsupported upload ledger version {version}: {path}")
    if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
        raise RuntimeError(f"Could not enable WAL for the upload ledger: {path}")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
            return
        legacy = path.with_name(LEGACY_FILENAME)
        state = json.loads(legacy.read_text(encoding="utf-8-sig")) if legacy.is_file() else {}
        if not isinstance(state, dict) or not isinstance(state.get("_meta", {}), dict):
            raise ValueError(f"Invalid upload ledger format: {legacy}")
        db.execute("""
            CREATE TABLE upload_records (
                record_key TEXT NOT NULL PRIMARY KEY,
                position INTEGER NOT NULL,
                payload TEXT NOT NULL CHECK (json_valid(payload)),
                recording_key TEXT GENERATED ALWAYS AS (json_extract(payload, '$.recording_key')),
                source_path TEXT GENERATED ALWAYS AS (json_extract(payload, '$.source_path')),
                fingerprint TEXT GENERATED ALWAYS AS (json_extract(payload, '$.fingerprint')),
                status TEXT GENERATED ALWAYS AS (json_extract(payload, '$.status')),
                youtube_id TEXT GENERATED ALWAYS AS (json_extract(payload, '$.youtube_id')),
                full_youtube_id TEXT GENERATED ALWAYS AS (json_extract(payload, '$.full_youtube_id'))
            )
        """)
        db.execute("CREATE INDEX upload_records_by_parent ON upload_records (recording_key)")
        db.execute("CREATE INDEX upload_records_by_fingerprint ON upload_records (fingerprint)")
        db.execute("""
            CREATE TABLE ledger_metadata (
                name TEXT NOT NULL PRIMARY KEY,
                value TEXT NOT NULL CHECK (json_valid(value))
            )
        """)
        db.execute("""
            CREATE VIEW daily_upload_counts AS
            SELECT metadata.name AS counter, entry.key AS day, entry.value AS count
            FROM ledger_metadata AS metadata, json_each(metadata.value) AS entry
            WHERE metadata.name IN (
                'full_uploads_by_date', 'shorts_by_date',
                'upload_attempts_by_pacific_date', 'quota_by_date'
            )
        """)
        _write_snapshot(db, state)
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


@contextmanager
def _connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.execute("PRAGMA synchronous=FULL")
        _initialize(db, path)
        yield db


def load_state(path):
    with _connect(path) as db, db:
        # Use one read snapshot for rows and counters, even if a writer commits between them.
        db.execute("BEGIN")
        state = {"_meta": {name: json.loads(value) for name, value in db.execute(
            "SELECT name, value FROM ledger_metadata"
        )}}
        state.update((key, json.loads(payload)) for key, payload in db.execute(
            "SELECT record_key, payload FROM upload_records ORDER BY position"
        ))
        return state


def save_state(path, state):
    with _connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _write_snapshot(db, state)


def upsert_record(path, key, record):
    """Atomically insert or update one ledger row without deleting unrelated concurrent rows."""
    payload = json.dumps(record, separators=(",", ":"))
    with _connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        next_pos = db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM upload_records").fetchone()[0]
        db.execute(
            """INSERT INTO upload_records (record_key, position, payload) VALUES (?, ?, ?)
               ON CONFLICT(record_key) DO UPDATE SET payload = excluded.payload
               WHERE upload_records.payload <> excluded.payload""",
            (key, next_pos, payload),
        )


def update_meta(path, name, value):
    """Atomically update one metadata key without overwriting unrelated counters."""
    encoded = json.dumps(value, separators=(",", ":"))
    with _connect(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO ledger_metadata (name, value) VALUES (?, ?)
               ON CONFLICT(name) DO UPDATE SET value = excluded.value
               WHERE ledger_metadata.value <> excluded.value""",
            (name, encoded),
        )
