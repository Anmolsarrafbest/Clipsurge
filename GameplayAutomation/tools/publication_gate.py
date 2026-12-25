"""Durable, process-safe daily Shorts slot gate.

Rules:
- Automated evening runs share MAX_SHORTS_PER_DAY (default 2 from .env, 1 when unset).
- `coop` is capped at 1 scheduled Short per IST day; any due/today co-op queue entry reserves
  1 slot so slot #2 stays available for non-coop / Delta Force Warfare runs.
- `priority` and `manual` uploads bypass the automated daily cap and do NOT consume automated
  slots, while still recording file SHA-256 digests to prevent duplicate sends of the same file.
- Unknown outcomes stay reserved.
"""
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clipsurge import env_config

STATE = Path(__file__).resolve().parents[1] / "state"
IST = timezone(timedelta(hours=5, minutes=30))
BYPASS_OWNERS = {"priority", "manual"}


class Held(RuntimeError):
    pass


def today():
    return datetime.now(IST).date().isoformat()


def daily_limit(limit=None):
    if limit is not None:
        return max(1, int(limit))
    return env_config.max_shorts_per_day(1)


def digest(file):
    with Path(file).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reserved(state=None):
    queue = (state or STATE) / "away-out-queue.json"
    rows = json.loads(queue.read_text("utf8")) if queue.exists() else {}
    return {
        r["date"]
        for r in rows.values()
        if r.get("status") in ("queued", "uploading") and r.get("date")
    }


def _ensure_schema(con):
    con.execute(
        "CREATE TABLE IF NOT EXISTS manual_claims("
        "digest TEXT PRIMARY KEY, day TEXT NOT NULL, owner TEXT NOT NULL)"
    )
    info = con.execute("PRAGMA table_info(slots)").fetchall()
    if not info:
        con.execute(
            "CREATE TABLE IF NOT EXISTS slots("
            "day TEXT NOT NULL, slot INTEGER NOT NULL, digest TEXT NOT NULL UNIQUE, "
            "owner TEXT NOT NULL, PRIMARY KEY(day, slot))"
        )
        return
    cols = {row[1] for row in info}
    if "slot" not in cols:
        con.execute("ALTER TABLE slots RENAME TO slots_legacy")
        con.execute(
            "CREATE TABLE slots("
            "day TEXT NOT NULL, slot INTEGER NOT NULL, digest TEXT NOT NULL UNIQUE, "
            "owner TEXT NOT NULL, PRIMARY KEY(day, slot))"
        )
        con.execute(
            "INSERT INTO slots(day, slot, digest, owner) "
            "SELECT day, 1, digest, owner FROM slots_legacy"
        )
        con.execute("DROP TABLE slots_legacy")


def _used_slots(con, day):
    rows = con.execute("SELECT slot, owner FROM slots WHERE day=?", (day,)).fetchall()
    return [r[0] for r in rows], [r[1] for r in rows]


def _can_claim_automated(owners, owner, has_coop_reservation, cap):
    if owner == "coop":
        if owners.count("coop") >= 1:
            return False, "Daily co-op Short limit (1) reached"
        if len(owners) >= cap:
            return False, f"Daily automated Short limit ({cap}) reached"
        return True, None
    # Non-coop automated owners (`nightly`, `desktop`): reserve 1 slot if a co-op Short is due today
    # and has not already claimed its slot today.
    coop_reserved_unclaimed = 1 if (has_coop_reservation and "coop" not in owners) else 0
    if len(owners) + coop_reserved_unclaimed >= cap:
        if coop_reserved_unclaimed and cap == 1:
            return False, "Today's slot belongs to a scheduled co-op Short"
        return False, f"Daily automated Short limit ({cap}) reached (co-op slot reserved)"
    return True, None


def available(owner, state=None, *, limit=None):
    if owner in BYPASS_OWNERS:
        return True
    state = state or STATE
    day = today()
    cap = daily_limit(limit)
    has_coop = any(d <= day for d in reserved(state))
    db = state / "short-slots.sqlite"
    if not db.exists():
        ok, _ = _can_claim_automated([], owner, has_coop, cap)
        return ok
    with closing(sqlite3.connect(db)) as con:
        info = con.execute("PRAGMA table_info(slots)").fetchall()
        if not info:
            ok, _ = _can_claim_automated([], owner, has_coop, cap)
            return ok
        owners = [r[0] for r in con.execute("SELECT owner FROM slots WHERE day=?", (day,)).fetchall()]
    ok, _ = _can_claim_automated(owners, owner, has_coop, cap)
    return ok


def claim(file, owner, state=None, *, limit=None):
    state = state or STATE
    state.mkdir(exist_ok=True, parents=True)
    file_id = digest(file)
    day = today()
    cap = daily_limit(limit)
    has_coop = any(d <= day for d in reserved(state))
    with closing(sqlite3.connect(state / "short-slots.sqlite", timeout=15)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        _ensure_schema(con)
        if con.execute("SELECT 1 FROM slots WHERE digest=?", (file_id,)).fetchone() or con.execute(
            "SELECT 1 FROM manual_claims WHERE digest=?", (file_id,)
        ).fetchone():
            raise Held("Daily Short slot or file already reserved")
        if owner in BYPASS_OWNERS:
            con.execute("INSERT INTO manual_claims(digest, day, owner) VALUES(?,?,?)", (file_id, day, owner))
            return
        used_nums, owners = _used_slots(con, day)
        ok, reason = _can_claim_automated(owners, owner, has_coop, cap)
        if not ok:
            raise Held(reason)
        next_slot = (max(used_nums) + 1) if used_nums else 1
        try:
            con.execute(
                "INSERT INTO slots(day, slot, digest, owner) VALUES(?,?,?,?)",
                (day, next_slot, file_id, owner),
            )
        except sqlite3.IntegrityError as exc:
            raise Held("Daily Short slot or file already reserved") from exc
