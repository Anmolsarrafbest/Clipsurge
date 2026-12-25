"""Read-only queue audit. Write a shortlist, never move media or publish."""
import argparse
from html import escape
import json
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import av

if __package__:
    from . import away_out_queue as queue, channel_uploads
else:
    import away_out_queue as queue
    import channel_uploads


def inspect(path):
    data = queue.probe(path)
    video = next(v for v in data["streams"] if v["codec_type"] == "video")
    legacy = data["format"].get("tags", {}).get("comment", "").startswith("coop-rainbow-v1 ")
    offset = 8 if legacy else 0
    length = float(video["duration"]) - offset
    frames = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.thread_count = 3
        container.seek(int(offset / stream.time_base), stream=stream)
        for frame in container.decode(stream):
            if frame.time < offset + len(frames)*.5:
                continue
            img = frame.reformat(width=144, height=256, format="gray").to_ndarray()
            frames.append(img[38:192, 8:-8])
    if len(frames) < 4:
        raise ValueError("Insufficient frames")
    change = np.abs(np.diff(np.asarray(frames, dtype=np.float32), axis=0)).mean(axis=(1, 2))
    return dict(body=round(length, 2), legacy=legacy, fps=video["avg_frame_rate"],
                tracks=sum(s["codec_type"] == "audio" for s in data["streams"]),
                opening=float(change[:4].mean()), active=float((change > 4).mean()),
                end=float(change[-4:].mean()), contrast=float(np.std(frames, axis=(1, 2)).mean()))


def score(stats, row, story):
    # Proxies inform editorial review. No loudness or game soundtrack terms.
    caps = story.get("captions", [])
    lines = [c for c in caps if c[2] in (0, 1) and "BEEP" not in c[3]]
    turns = sum(a[2] != b[2] for a,b in zip(lines, lines[1:]))
    dialogue = " ".join(c[3] for c in lines)
    hook = (lines[0][3] if lines else row.get("title", ""))
    exchange = len(re.findall(r"[!?]", dialogue))
    return dict(hook=min(25, round(stats["opening"]*.7)+6+5*bool(re.search(r"[!?]", hook))),
                comedy=min(25, 3+exchange+turns+4*bool(re.search(
                    r"\b(ky[aun]|kaise|nahi|bhai|arre|yaar|kaun|hansi)\b", dialogue, re.I))),
                interaction=min(15, 2*turns+min(len(lines),5)),
                pace=round(15*stats["active"]), clarity=min(10,round(stats["contrast"]/5)),
                ending=min(10,round(stats["end"]*.35)+3*bool(lines and re.search(r"[!?]",lines[-1][3]))))


def write_report(folder, result):
    (folder/"report.json").write_text(json.dumps(result,indent=2),"utf8")
    rows = []
    for r in sorted(result,key=lambda r:(not r["selected"],r.get("date",""),-r["score"])):
        status = r.get("date") or ("Shortlist" if r["selected"] else "Hold")
        why = r.get("reason") or "Eligible for editorial review"
        parts = r.get("parts",{})
        cells = "".join(f'<td>{parts.get(k,"–")}</td>' for k in
                        ("hook","comedy","interaction","pace","clarity","ending"))
        rows.append(f'<tr><td>{escape(status)}</td><td>{escape(r["file"])}</td>'
                    f'<td><strong>{r["score"]}</strong></td>{cells}<td>{escape(why)}</td></tr>')
    html = """<!doctype html><meta charset="utf-8"><title>ClipSurge · Shorts audit</title>
    <style>body{font:16px/1.5 system-ui;margin:4%;background:#101622;color:#e3e7f1}
    td,th{padding:11px;text-align:left;border-bottom:1px solid #35435c}
    th{position:sticky;top:0;background:#1e293b;color:#73efa9}td:first-child{white-space:nowrap;color:#74d4fc}
    table{border-collapse:collapse}p{max-width:850px;color:#b7c9dc}</style>
    <h1>Hinglish gaming Shorts</h1>
    <p>Scores reflect the original edits after skipping their repeated intros.
    The visual measures use changes between frames and contrast. Dialogue measures use
    speaker turns and reaction cues in available timed scripts. Missing dialogue data
    lowers the score. These are editorial estimates, not predictions of views.</p>"""
    html += f"<h2>{len(result)} audited · {sum(r['selected'] for r in result)} selected</h2>"
    html += """<table><tr><th>Release</th><th>Original file</th><th>Total /100</th>
    <th>Hook /25</th><th>Comedy /25</th><th>Interaction /15</th><th>Pace /15</th>
    <th>Clarity /10</th><th>Ending /10</th><th>Reason</th></tr>"""
    (folder/"report.html").write_text(html+"".join(rows)+"</table>","utf8")


def audit(folder, limit=11, offline=False):
    if not 10 <= limit <= 12:
        raise ValueError("Select 10 to 12 at most")
    folder.mkdir(exist_ok=True, parents=True)
    snapshot = folder / "away-out-queue.json"
    rows = json.loads((snapshot if snapshot.exists() else queue.STATE).read_text("utf8"))
    stories = {s["file"]:s for p in folder.glob("[0-9]*.json")
               for s in [json.loads(p.read_text("utf8"))]}
    if offline:
        videos = json.loads((folder/"channel.json").read_text("utf8"))
    else:
        with queue.youtube_upload._client() as api:
            videos = channel_uploads.fetch(api)
    def check(pair):
        name,row = pair
        file = queue.queued_file(name,row)
        story = stories.get(name,{})
        held = queue.export_folder(row)/"Held"/name
        if held.exists():
            file = held
        if not file.is_file() or file.resolve() != file:
            return dict(file=name, score=0, reason="Missing original edit")
        stats = inspect(file)
        parts = score(stats, row, story)
        match = any(channel_uploads.match(videos,file,row.get("title"),queue.probe,original=version)
                    for version in (None, row.get("intro_original")))
        reason = ""
        if match or name in queue.EXCLUDED or name in queue.UPLOADED:
            reason = "Duplicate or excluded"
        elif not story or not Path(story["source"]).is_file() or not story.get("captions"):
            reason = "No confirmed original and timed dialogue mapping"
        elif story.get("editorial_hold"):
            reason = story["editorial_hold"]
        print(name, sum(parts.values()), reason, flush=True)
        return dict(file=name, score=sum(parts.values()), parts=parts, stats=stats, reason=reason)
    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(check,[(k,r) for k,r in rows.items() if r["status"] in ("queued","held-legacy")]))
    result.sort(key=lambda r:(bool(r["reason"]),-r["score"],r["file"]))
    picks = [r for r in result if not r["reason"]][:limit]
    for r in result:
        r["selected"] = r in picks
        if not r["reason"] and not r["selected"]:
            r["reason"]="Outside shortlist"
    write_report(folder,result)
    return picks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=queue.STATE.parent/"shorts-audit")
    parser.add_argument("--limit", type=int, default=11)
    parser.add_argument("--offline",action="store_true",help="Use a previously fetched channel snapshot")
    args = parser.parse_args()
    audit(args.folder,args.limit,args.offline)
