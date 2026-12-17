"""Read-only experiment summaries. Never include resumable URLs or OAuth state."""
import csv
from html import escape
from io import StringIO
from math import ceil
from statistics import median

from analytics_feedback import write_json
from shorts_inventory import TRIAL, read

MEASURES = ("views", "late_feed", "estimatedMinutesWatched", "averageViewPercentage",
            "engaged_views_share", "completion", "likes", "subscribersGained")


def plateau(days):
    if sum(day["views"] for day in days) < 500:
        return False
    peak = 0
    for i, day in enumerate(days[:-2]):
        peak = max(peak, day["feed"])
        if peak and max(days[i+1]["feed"], days[i+2]["feed"]) <= peak * .1:
            return True
    return False


def summarize(rows):
    result = {}
    for metric in MEASURES:
        values = [row[metric] for row in rows if row.get(metric) is not None]
        if values:
            result[metric] = round(median(values), 4)
    return result


def decision(rows):
    matched = []
    for pair in sorted({row["pair"] for row in rows}):
        members = [row for row in rows if row["pair"] == pair and row["complete"]]
        if len(members) == 2 and abs(members[0]["hours"] - members[1]["hours"]) <= 6:
            matched.extend(members)
    groups = {group: summarize([r for r in matched if r["group"] == group]) for group in ("A", "B")}
    result = dict(pairs=len(matched)//2, medians=groups, recommendation="Collecting seven-day results")
    if not rows:
        result["recommendation"] = "No eligible pairs"
    elif all(row["complete"] for row in rows):
        result["recommendation"] = "Exploratory only — fewer than six comparable pairs"
        if len(matched) >= 12:
            result["recommendation"] = "Inconclusive"
            for group, other in (("A", "B"), ("B", "A")):
                a, b = groups[group], groups[other]
                if (all(a[m] > b[m] and a[m] >= 1.2 * b[m] for m in ("views", "late_feed"))
                        and a["estimatedMinutesWatched"] >= .9 * b["estimatedMinutesWatched"]):
                    result["recommendation"] = "Favor " + ("standard cuts" if group == "A" else "action-first cuts")
    return result


def generate(folder, state, report):
    cache = folder / TRIAL
    inventory = read(cache / "inventory.json")
    planned = (cache / "plan.json").exists()
    plan = read(cache / "plan.json") if planned else {}
    rows = []
    for item in plan.get("assignments", []):
        record = state.get(item["slot"], {})
        video_id = record.get("youtube_id")
        data = report["videos"].get(video_id, {})
        windows = data.get("checkpoints", {})
        window = windows.get("7d", {})
        metrics = window.get("metrics", {})
        daily = dict(sorted(data.get("daily", {}).items()))
        days = list(daily.values())
        settled = all(day["settled"] for day in days)
        curve = metrics.get("retention_curve", [])
        row = dict(fp=item["fp"], slot=item["slot"], game=item["game"], category=item["category"], group=item["group"],
                   pair=item["pair"], status=record.get("status", "planned"), youtube_id=video_id,
                   title=record.get("title"), length=record.get("length"), hours=window.get("window_hours"),
                   checkpoints=windows, daily=daily, plateau=settled and plateau(days),
                   late_feed=sum(day["feed"] for day in days[2:7]) if len(days) == 7 else None,
                   completion=curve[-1][1] if curve and curve[-1][0] >= .99 else None,
                   complete=settled and len(days) == 7 and "views" in metrics and "estimatedMinutesWatched" in metrics,
                   milestones=[n for n in (1400, 2000, 5000, 10000) if metrics.get("views", 0) >= n])
        row.update({m: metrics.get(m) for m in (*MEASURES, "averageViewDuration", "engagedViews")
                    if m not in row})
        rows.append(row)
    verdict = decision(rows)
    if not planned:
        verdict["recommendation"] = "Scanning footage"
    historical = [entry["checkpoints"]["7d"]["metrics"] for entry in report["videos"].values()
                  if not entry.get("experiment") and entry.get("checkpoints", {}).get("7d", {}).get("metrics")]
    remaining = sum(not r["youtube_id"] for r in rows)
    detected = plan.get("detected", {})
    if not planned:
        for fp in inventory["sources"]:
            key = fp.split(":")[1]
            for suffix in ("scan", "motion", "kills"):
                path = cache / f"{key}.{suffix}.json"
                if path.exists():
                    entry = read(path)
                    detected[fp] = len(entry if isinstance(entry, list) else entry.get("peaks", entry.get("fights", [])))
                    break
    summary = dict(updated=report["updated_at"], api=report["status"], sources=inventory["sources"],
                   archives=inventory["archives"], detected=detected,
                   historical=summarize(historical), baseline_count=len(historical),
                   reserve_days=ceil(remaining / 2) if planned else None, remaining=remaining,
                   rows=rows, **verdict)
    write_json(folder / "shorts-experiment.json", summary)
    columns = ["slot", "game", "category", "group", "pair", "status", "youtube_id", "length", "hours",
               "complete", "plateau", *MEASURES, "averageViewDuration", "engagedViews"]
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(columns + ["views_24h", "views_48h"] + [f"feed_day_{i}" for i in range(1, 8)])
    for row in rows:
        feeds = [day["feed"] for day in row["daily"].values()]
        writer.writerow([row[c] for c in columns] +
                        [row["checkpoints"].get(k, {}).get("metrics", {}).get("views") for k in ("24h", "48h")] +
                        feeds + [None] * (7 - len(feeds)))
    for ext, contents in (("csv", output.getvalue()), ("html", dashboard(summary))):
        temp = folder / f"shorts-experiment.{ext}.tmp"
        temp.write_text(contents, encoding="utf-8", newline="")
        temp.replace(folder / f"shorts-experiment.{ext}")
    return summary


def table(labels, records):
    def cell(value):
        return escape(str(value)) if value is not None else "—"
    head = "".join(f"<th>{cell(label)}</th>" for label in labels)
    body = "".join("<tr>" + "".join(f"<td>{cell(value)}</td>" for value in record) + "</tr>"
                   for record in records)
    return f"<div><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def dashboard(data):
    rows = data["rows"]
    count = len(rows) - data["remaining"]
    reserve = data["reserve_days"]
    available = "Pending" if reserve is None else f"{reserve} days at two per day"
    html = """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>ClipSurge | Shorts performance</title>
    <style>body{background:#10161e;color:#edf2f6;max-width:1120px;margin:auto;padding:4vw;
    font:16px/1.55 system-ui}h1{font-size:clamp(28px,4vw,50px);line-height:1.1}h2{margin:2em 0 .5em}
    small,p{color:#b1c3d2}strong,a,summary{color:#65e2c4}table{width:100%;border-collapse:collapse;
    text-align:left;font-size:14px;font-variant-numeric:tabular-nums}td,th{padding:10px;border-bottom:1px solid #314151}
    th{color:#aec4df;background:#1c2938}div{overflow:auto}svg{width:100%;max-width:500px;background:#1c2938}
    summary{cursor:pointer;padding:.6em 0}</style><body>"""
    progress = (f"{count} of {len(rows)} published · {data['pairs']} matched pairs · Reserve {available}"
                if reserve is not None else f"{len(data['detected'])} of {len(data['sources'])} recordings analyzed")
    html += f"""<small>THE CRIMSON BLADE &nbsp; / &nbsp; CLIPSURGE</small><h1>Shorts performance</h1>
    <strong>{escape(data['recommendation'])}</strong>
    <p>{progress}</p>
    <p>Analytics {escape(data['api'])} · {escape(data['updated'])} · <a href="shorts-experiment.csv">Download CSV</a></p>
    <h2>Footage</h2><p>{data['archives']} archive files inspected. Highlight counts precede duplicate checks.</p>"""
    html += table(["Game", "Recording", "Minutes", "Detected", "Planned cuts"],
                  [(s["game"], s["path"].replace("\\", "/").split("/")[-1], round(s["duration"]/60),
                    data["detected"].get(fp), sum(r["fp"] == fp for r in data["rows"]) if reserve is not None else None)
                   for fp, s in data["sources"].items()])
    html += "<h2>Seven-day medians</h2><p>A uses standard edits. B opens on action. Only matched pairs enter the comparison.</p>"
    groups = list(data["medians"].items()) + [(f"Historical ({data['baseline_count']})", data["historical"])]
    for game in sorted({r["game"] for r in rows}):
        for group in ("A", "B"):
            groups.append((game + " " + group, summarize([r for r in rows if r["game"] == game
                                                         and r["group"] == group and r["complete"]])))
    html += table(["Group", "Views", "Feed days 3–7", "Watch min", "Viewed %", "Engaged share", "End ratio"],
                  [[name] + [values.get(m) for m in MEASURES[:6]] for name, values in groups])
    html += "<h2>Queue and results</h2>"
    html += table(["Slot", "Game", "Highlight", "Seconds", "Status", "24h", "48h", "7d", "Plateau", "Milestones"],
                  [[r["slot"], r["game"], r["title"] or r["category"], r["length"], r["status"]] +
                   [r["checkpoints"].get(k, {}).get("metrics", {}).get("views") for k in ("24h", "48h", "7d")] +
                   ["Yes" if r["plateau"] else ("No" if r["complete"] else None),
                    ", ".join(map(str, r["milestones"]))] for r in rows])
    html += "<h2>Daily traffic and retention</h2><p>Pacific dates. Day one includes the publication day. Allow 72 hours for reporting.</p>"
    for row in rows:
        if not row["youtube_id"]:
            continue
        html += f"<details><summary>{escape(row['slot'])} · {escape(row['title'] or row['game'])}</summary>"
        html += table(["Date", "Views", "Shorts feed", "Search"],
                      [[day, m["views"], m["feed"], m["search"]] for day, m in row["daily"].items()])
        for key in ("24h", "48h", "7d"):
            curve = row["checkpoints"].get(key, {}).get("metrics", {}).get("retention_curve")
            if curve:
                points = " ".join(f"{x*400:.2f},{150-y*100:.2f}" for x, y in curve)
                html += f'<p>{key} retention · start to finish</p><svg viewBox="0 0 400 152"><path d="M0 50H400" stroke="#8195ac"/><polyline points="{points}" stroke="#65e2c4" fill="none" stroke-width="2"/></svg>'
        html += "</details>"
    return html + "</body></html>"
