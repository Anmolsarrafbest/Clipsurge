# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Make the talking-point outline for one video and print it. Usage: outline_demo.py <job id suffix> [en|ar] [redo]"""
import os, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from clipsurge import outline
jid = next(p for p in os.listdir(ROOT / "data/jobs") if p.endswith(sys.argv[1])); lang = sys.argv[2] if len(sys.argv) > 2 else "en"
t0 = time.time(); r = outline.redo(jid, lang) if "redo" in sys.argv else outline.status(jid, lang)
while r["state"] == "running": print(f"  {r['pct']:.0%} {r['note']}", flush=True); time.sleep(4); r = outline.status(jid, lang)
print("state", r["state"], f"{time.time() - t0:.0f}s", r.get("error", ""))
if r["state"] == "done":
    print("ABOUT:", r["summary"][:600], "| topic:", r["topic"]); print(len(r["points"]), "points,", sum(1 for p in r["points"] if p.get("key")), "key, failed parts:", r["parts_failed"])
    for p in r["points"][:12]: print(f"{'*' if p.get('key') else ' '} {outline.mmss(p['start'])}-{outline.mmss(p['end'])} ({p['end']-p['start']:.0f}s) {p['title']} :: {p['explain'][:110]}")
