"""Read owner analytics and recommend cut choices from comparable published Shorts."""
import argparse
from contextlib import suppress
from datetime import datetime, time, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
import re
from statistics import median
import sys
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

from google.auth.exceptions import GoogleAuthError
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error

_ROOT = Path(__file__).resolve().parent.parent
for _path in (_ROOT / "analytics", _ROOT / "tools"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import youtube_upload
from upload_ledger import LEDGER_FILENAME, load_state


REPORT_NAME = "analytics-insights.json"
CUT_FIELDS = ("mode", "length", "lead_seconds", "first_hit_offset", "payoff_offset",
              "opening_variant", "opening_experiment", "crop_mode")
CHECKPOINTS = {"48h": 48, "24h": 24, "7d": 168}
METRICS = ("views", "engagedViews", "averageViewDuration", "averageViewPercentage",
           "estimatedMinutesWatched", "likes", "subscribersGained")
MIN_VIEWS = 50
MIN_EXPERIMENT_PAIRS = 4
MIN_RELATIVE_LIFT = .10
PACIFIC = ZoneInfo("America/Los_Angeles")
API_DELAY = timedelta(hours=72)
MAX_WINDOWS_PER_RUN = 12
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.close()
            temporary.replace(path)
        finally:
            stream.close()
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


def _read_report(state_dir):
    try:
        report = json.loads((state_dir / REPORT_NAME).read_text(encoding="utf-8"))
        if isinstance(report, dict) and report.get("version") == 1:
            return report
    except (OSError, ValueError):
        pass
    return {}


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result.astimezone(timezone.utc) if result.tzinfo else None


def checkpoint_window(uploaded, hours):
    """Use the Pacific midnight closest to the requested post-upload age."""
    ideal = (uploaded + timedelta(hours=hours)).astimezone(PACIFIC)
    before = datetime.combine(ideal.date(), time.min, PACIFIC).astimezone(timezone.utc)
    after = datetime.combine(ideal.date() + timedelta(days=1), time.min, PACIFIC).astimezone(timezone.utc)
    cutoff = min((before, after), key=lambda midnight: abs(midnight - ideal))
    start = uploaded.astimezone(PACIFIC).date()
    end = cutoff.astimezone(PACIFIC).date() - timedelta(days=1)
    return {
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "window_hours": round((cutoff - uploaded).total_seconds() / 3600, 3),
    }, cutoff + API_DELAY


def _rows(report):
    columns = [column["name"] for column in report.get("columnHeaders", ())]
    return [dict(zip(columns, row)) for row in report.get("rows") or ()]


def _number(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _at(curve, position):
    if not curve:
        return None
    nearest = min(curve, key=lambda point: abs(point[0] - position))
    return nearest[1] if abs(nearest[0] - position) <= .011 else None


def fetch_video_metrics(yt_analytics, video_id, start_date, end_date):
    query = yt_analytics.reports().query
    common = dict(ids="channel==MINE", filters=f"video=={video_id}",
                  startDate=start_date, endDate=end_date)
    totals = _rows(query(metrics=",".join(METRICS), **common).execute())
    if not totals or not _number(totals[0].get("views")):
        return {}
    summary = {key: totals[0][key] for key in METRICS if _number(totals[0].get(key))}
    summary["engaged_views_share"] = _engagement(summary)
    if not summary["views"]:
        return summary
    retention = _rows(query(metrics="audienceWatchRatio", dimensions="elapsedVideoTimeRatio",
                            sort="elapsedVideoTimeRatio", maxResults=200, **common).execute())
    curve = [[row["elapsedVideoTimeRatio"], row["audienceWatchRatio"]] for row in retention
             if _number(row.get("elapsedVideoTimeRatio")) and _number(row.get("audienceWatchRatio"))]
    summary["retention"] = {name: _at(curve, position) for name, position in
                            (("5%", .05), ("15%", .15), ("50%", .50), ("85%", .85))}
    summary["retention_curve"] = curve
    return summary


def _engagement(clip):
    engaged = clip.get("engagedViews")
    if _number(engaged) and clip["views"] > 0 and engaged <= clip["views"]:
        return engaged / clip["views"]
    return None


def _comparable(left, right):
    return (
        left["age_basis"] == right["age_basis"]
        and abs(left["window_hours"] - right["window_hours"]) <= 6
        and abs(left["length"] - right["length"]) <= max(3, .2 * min(left["length"], right["length"]))
    )


def _pair_experiment(rows):
    standard = [row for row in rows if row["opening_variant"] == "standard"]
    tight = [row for row in rows if row["opening_variant"] == "tight"]
    edges = sorted(
        (abs(a["window_hours"] - b["window_hours"]), abs(a["length"] - b["length"]), i, j)
        for i, a in enumerate(standard) for j, b in enumerate(tight) if _comparable(a, b)
    )
    left, right = set(), set()
    pairs = []
    for _, _, i, j in edges:
        if i not in left and j not in right:
            left.add(i)
            right.add(j)
            pairs.append((standard[i], tight[j]))
    return pairs, len(standard), len(tight)


def _experiment(rows, checkpoint):
    eligible = [row for row in rows if row["mode"] == "spiral-abyss"
                and row["crop_mode"] == "centered-9:16" and row.get("opening_experiment")
                and row.get("opening_variant") in {"standard", "tight"}]
    pairs, standard_count, tight_count = _pair_experiment(eligible)
    report = {"checkpoint": checkpoint, "standard_count": standard_count,
              "tight_count": tight_count, "matched_pairs": len(pairs), "winner": None, "metrics": {}}
    if checkpoint == "24h" or len(pairs) < MIN_EXPERIMENT_PAIRS:
        return report
    winners = set()
    for metric, getter in (("averageViewPercentage", lambda row: row.get("averageViewPercentage")),
                           ("engaged_views_share", _engagement)):
        values = [(getter(a), getter(b)) for a, b in pairs]
        values = [(a, b) for a, b in values if _number(a) and _number(b)]
        if len(values) < MIN_EXPERIMENT_PAIRS:
            continue
        standard, tight = [median(group) for group in zip(*values)]
        report["metrics"][metric] = {"standard_median": standard, "tight_median": tight,
                                     "matched_pairs": len(values)}
        if standard > 0 and tight > 0:
            if tight / standard >= 1 + MIN_RELATIVE_LIFT:
                winners.add("tight")
            if standard / tight >= 1 + MIN_RELATIVE_LIFT:
                winners.add("standard")
    if len(winners) == 1:
        report["winner"] = winners.pop()
    return report


def _pattern_hints(rows, checkpoint):
    groups = {}
    for row in rows:
        key = (row["game"], row["mode"], row["crop_mode"])
        groups.setdefault(key, []).append(row)
    hints = []
    for (game, mode, crop), group in groups.items():
        if not mode:
            continue
        slow_openings, pre_payoff_drops = [], []
        for clip in group:
            lead = clip.get("lead_seconds")
            if not _number(lead) or lead < 3:
                continue
            peers = [row for row in group if row is not clip and _comparable(clip, row)]
            if len(peers) < 3:
                continue
            baselines = [value for row in peers if (value := _engagement(row)) is not None]
            engagement = _engagement(clip)
            curve = clip.get("retention_curve", ())
            payoff = clip.get("payoff_offset")
            if not _number(payoff) or not .15 < payoff / clip["length"] < 1:
                continue
            opening, before, at_payoff = (_at(curve, position) for position in
                (.05, (payoff - 1) / clip["length"], payoff / clip["length"]))
            if opening is None or at_payoff is None:
                continue
            if ((opening <= .55 or (engagement is not None and len(baselines) >= 3
                                    and engagement <= .85 * median(baselines)))
                    and at_payoff >= .6):
                slow_openings.append(clip["youtube_id"])
            if opening >= .7 and before is not None and opening - before >= .2:
                pre_payoff_drops.append(clip["youtube_id"])
        for code, ids, message in (
            ("weak_opening_visible_payoff", slow_openings, "Keep this moment type and test a shorter lead-in."),
            ("drop_before_payoff", pre_payoff_drops, "Test an earlier payoff or trim the lead-in."),
        ):
            if len(ids) >= 2:
                hints.append({"pattern": code, "game": game, "mode": mode, "crop_mode": crop,
                              "checkpoint": checkpoint, "video_ids": ids, "message": message})
    return hints


def channel_shorts_summary(records):
    """Summarize all settled Shorts by (game, duration_bucket), including manually uploaded clips."""
    buckets = {}
    for video_id, row in records.items():
        best_cp = None
        for cp in ("7d", "48h", "24h"):
            m = ((row.get("checkpoints") or {}).get(cp) or {}).get("metrics") or {}
            if _number(m.get("views")) and m["views"] >= MIN_VIEWS:
                best_cp = m
                break
        if not best_cp:
            continue
        dur = row.get("length")
        if not _number(dur) or dur <= 0:
            dur = _runtime(row.get("duration"))
        bname = "unknown" if not dur else ("<=35s" if dur <= 35 else ("36-65s" if dur <= 65 else ">65s"))
        key = (row.get("game") or "Unknown", bname)
        buckets.setdefault(key, []).append(best_cp)
    summary = []
    for (game, bname), items in sorted(buckets.items()):
        eng = [x["engaged_views_share"] for x in items if _number(x.get("engaged_views_share"))]
        avg = [x["averageViewPercentage"] for x in items if _number(x.get("averageViewPercentage"))]
        r50 = [(x.get("retention") or {}).get("50%") for x in items if _number((x.get("retention") or {}).get("50%"))]
        summary.append({
            "game": game,
            "duration_bucket": bname,
            "count": len(items),
            "median_views": round(median(x["views"] for x in items)),
            "median_engaged_share": round(median(eng), 3) if eng else None,
            "median_avg_view_pct": round(median(avg), 1) if avg else None,
            "median_retention_50": round(median(r50), 3) if r50 else None,
        })
    return summary


def evaluate_patterns(records):
    """Compare within a checkpoint, matched by actual coverage and rendered length."""
    samples = {checkpoint: [] for checkpoint in CHECKPOINTS}
    for video_id, row in records.items():
        if row.get("experiment"):
            continue
        for checkpoint, window in row.get("checkpoints", {}).items():
            metrics = window.get("metrics", {})
            if (checkpoint in samples and metrics.get("views", 0) >= MIN_VIEWS
                    and _number(row.get("length")) and row["length"] > 0):
                samples[checkpoint].append({**row, **metrics, "youtube_id": video_id,
                                            "window_hours": window["window_hours"]})
    experiments = [_experiment(samples[checkpoint], checkpoint) for checkpoint in CHECKPOINTS]
    winners = {result["winner"] for result in experiments if result["winner"]}
    recommendations = [hint for checkpoint, rows in samples.items() for hint in _pattern_hints(rows, checkpoint)]
    winner = next(iter(winners)) if len(winners) == 1 else None
    if winner:
        recommendations.insert(0, {
            "pattern": "spiral_abyss_opening", "opening_variant": winner,
            "message": f"Test using the {winner} opening as the Spiral Abyss default.",
        })
    return {
        "experiments": experiments,
        "recommendations": recommendations,
        "preferred_opening": winner,
        "channel_shorts_summary": channel_shorts_summary(records),
    }


def preferred_opening(state_dir):
    report = _read_report(state_dir)
    updated = _timestamp(report.get("updated_at"))
    if (report.get("status") == "ok" and updated
            and datetime.now(timezone.utc) - updated < timedelta(days=7)):
        winner = report.get("preferred_opening")
        if winner in {"standard", "tight"}:
            return winner
    return None


def _runtime(value):
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value or "")
    if match:
        hours, minutes, seconds = (int(part or 0) for part in match.groups())
        return 3600 * hours + 60 * minutes + seconds
    return None


def _collect(api, rows, snapshots, now):
    for video_id in rows:
        snapshots.setdefault(video_id, {})
    legacy_ids = [video_id for video_id, prior in snapshots.items()
                  if not _timestamp(rows[video_id].get("uploaded_at")) and not prior.get("published_at")
                  and now - (_timestamp(prior.get("publication_checked_at")) or datetime.min.replace(tzinfo=timezone.utc))
                  >= timedelta(days=1)][:50]
    if legacy_ids:
        try:
            legacy = youtube_upload.short_publication_details(legacy_ids)
        except (HttpError, GoogleAuthError, HttpLib2Error, OSError) as exc:
            legacy = {}
            print(f"Analytics: older Short publication times unavailable ({type(exc).__name__}).", flush=True)
        for video_id in legacy_ids:
            snapshots[video_id].update(legacy.get(video_id, {}), publication_checked_at=now.isoformat())

    due = []
    for video_id, prior in snapshots.items():
        record = rows[video_id]
        prior["experiment"] = record.get("experiment")
        uploaded = _timestamp(record.get("uploaded_at"))
        timestamp = uploaded or _timestamp(prior.get("published_at"))
        if timestamp is None:
            continue
        sidecar = {} if record.get("length") else youtube_upload.reel_metadata(record.get("reel"))
        prior.update({field: record.get(field) if record.get(field) is not None else sidecar.get(field)
                      for field in CUT_FIELDS})
        prior["game"] = record.get("game")
        prior["mode"] = prior["mode"] or record.get("preset")
        prior["length"] = prior["length"] or _runtime(prior.get("duration"))
        prior["uploaded_at"] = record.get("uploaded_at")
        basis = "uploaded_at" if uploaded else "published_at"
        if prior.get("age_basis") != basis:
            prior["checkpoints"] = {}
            prior["age_basis"] = basis
        checkpoints = prior.setdefault("checkpoints", {})
        for rank, (checkpoint, hours) in enumerate(CHECKPOINTS.items()):
            window, ready_at = checkpoint_window(timestamp, hours)
            last = checkpoints.get(checkpoint, {})
            checked_at = _timestamp(last.get("checked_at"))
            if now < ready_at or (last.get("metrics", {}).get("retention_curve") and checked_at
                                  and "estimatedMinutesWatched" in last["metrics"]
                                  and now - checked_at < timedelta(days=28)):
                continue
            if checked_at and now - checked_at < timedelta(days=1):
                continue
            due.append((not prior["experiment"], checked_at or datetime.min.replace(tzinfo=timezone.utc),
                        rank, video_id, checkpoint, window))
    for _, _, _, video_id, checkpoint, window in sorted(due)[:MAX_WINDOWS_PER_RUN]:
        data = fetch_video_metrics(api, video_id, window["start_date"], window["end_date"])
        snapshots[video_id]["checkpoints"][checkpoint] = {
            **window, "checked_at": now.isoformat(), "metrics": data,
        }
    for video_id, entry in snapshots.items():
        if not entry.get("experiment") or not _timestamp(entry.get("uploaded_at")):
            continue
        start = _timestamp(entry["uploaded_at"]).astimezone(PACIFIC).date()
        daily = entry.setdefault("daily", {})
        for offset in range(7):
            day = start + timedelta(days=offset)
            cutoff = datetime.combine(day + timedelta(days=1), time.min, PACIFIC)
            previous = daily.get(day.isoformat())
            if now < cutoff + API_DELAY or previous and previous.get("settled"):
                continue
            query = api.reports().query(ids="channel==MINE", filters=f"video=={video_id}",
                                        startDate=day.isoformat(), endDate=day.isoformat(),
                                        dimensions="insightTrafficSourceType", metrics="views")
            counts = {row["insightTrafficSourceType"]: row["views"] for row in _rows(query.execute())}
            daily[day.isoformat()] = dict(views=sum(counts.values()), feed=counts.get("SHORTS", 0),
                                          settled=bool(counts) or now >= cutoff + timedelta(days=7),
                                          search=counts.get("YT_SEARCH", 0))


def refresh(state, state_dir, *, now=None):
    """Refresh read-only analytics independently of upload and rendering outcomes."""
    now = now or datetime.now(timezone.utc)
    rows = {row["youtube_id"]: row for row in state.values()
            if isinstance(row, dict) and not row.get("never_upload")
            and isinstance(row.get("youtube_id"), str) and VIDEO_ID.fullmatch(row["youtube_id"])}
    previous = _read_report(state_dir)
    snapshots = {key: entry for key, entry in previous.get("videos", {}).items() if key in rows}
    status, detail = "ok", None
    try:
        if not rows:
            status = "no_uploaded_shorts"
        else:
            with youtube_upload.youtube_analytics_client() as api:
                _collect(api, rows, snapshots, now)
    except youtube_upload.AnalyticsUnavailable as exc:
        status, detail = "setup_required", str(exc)
    except HttpError as exc:
        status = "api_unavailable"
        detail = ("Enable YouTube Analytics API and reconnect YouTube."
                  if exc.resp.status in (401, 403) else f"YouTube Analytics returned HTTP {exc.resp.status}.")
    except (GoogleAuthError, HttpLib2Error, OSError, ValueError, KeyError, TypeError) as exc:
        status, detail = "api_unavailable", f"YouTube Analytics unavailable ({type(exc).__name__})."
    results = evaluate_patterns(snapshots) if status == "ok" else evaluate_patterns({})
    report = {"version": 1, "updated_at": now.isoformat(), "status": status,
              "window_basis": "Closest Pacific midnight to the target age; comparisons allow up to 6 hours of difference.",
              "engagement_basis": "Engaged views divided by API views; distinct from Studio's stayed-to-watch rate.",
              "videos": snapshots, **results}
    if detail:
        report["detail"] = detail
        print(f"Analytics: {detail}", flush=True)
    try:
        write_json(state_dir / REPORT_NAME, report)
    except (OSError, ValueError) as exc:
        print(f"Analytics report could not be written ({type(exc).__name__}).", file=sys.stderr, flush=True)
    if status == "ok":
        for entry in report["recommendations"]:
            print(f"Analytics: {entry['message']}", flush=True)
        if not report["recommendations"]:
            print("Analytics: collecting comparable Short results.", flush=True)
    if (state_dir / "retention-v1" / "inventory.json").exists():
        import shorts_report
        shorts_report.generate(state_dir, state, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=_ROOT / "state")
    args = parser.parse_args()
    refresh(load_state(args.state / LEDGER_FILENAME), args.state)
