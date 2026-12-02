# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""For each shot the speaker plan picks, save a mouth sheet of every face so a person (or a vision model) can check
that the chosen face is the one talking. Usage: speaker_check.py JOB CLIP"""
import json, sys, subprocess
sys.path.insert(0, "F:/Cliptastic")
import numpy as np
from pathlib import Path
from PIL import Image, ImageDraw
from clipsurge import speaker, analyze
from clipsurge.config import FFMPEG
J, CID = sys.argv[1], int(sys.argv[2]); OUT = Path(sys.argv[3] if len(sys.argv) > 3 else ".")
jd = Path("F:/Cliptastic/data/jobs") / J; j = json.load(open(jd / "job.json", encoding="utf-8"))
c = next(x for x in j["clips"] if x["id"] == CID); W, H = j["info"]["width"], j["info"]["height"]
tr = analyze.load_transcript(jd / "transcript.json"); src = jd / j.get("video", "source.mp4")
r = speaker.plan(src, c["start"], c["end"], W, H, tr["words"], duration=j["info"]["duration"], log=print)
a = r["analysis"]
box = {i: [float(np.median([b[k] for b in a["tracks"][i].values()])) for k in range(4)] for i in a["ids"]}
order = sorted(a["ids"], key=lambda i: box[i][0])
print("how", a.get("how"), "faces left->right", order)
for n, s in enumerate(r["segments"]):
    t0 = s["t0"] + min(1.0, (s["t1"] - s["t0"]) / 4); ts = [t0 + k * 0.3 for k in range(8)]
    sheet = Image.new("RGB", (8 * 140, len(order) * 140)); d = ImageDraw.Draw(sheet)
    for col, t in enumerate(ts):
        raw = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{c['start'] + t:.3f}", "-i", str(src), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        if len(raw) < W * H * 3: continue
        im = Image.frombytes("RGB", (W, H), raw)
        for row, i in enumerate(order):
            fr = [b for f, b in a["tracks"][i].items() if abs(f / speaker.FPS - t) < 1.5] or [box[i]]
            x, y, w, h = [float(np.median([b[k] for b in fr])) for k in range(4)]; cx, cy = x + w / 2, y + h * 0.72
            sheet.paste(im.crop((int(cx - w * .45), int(cy - w * .45), int(cx + w * .45), int(cy + w * .45))).resize((140, 140)), (col * 140, row * 140))
            if col == 0: d.text((4, row * 140 + 4), f"row{row}" + (" CHOSEN" if i == s["id"] else ""), fill=(255, 0, 0))
    words = " ".join(w["w"] for w in tr["words"] if c["start"] + ts[0] <= w["s"] <= c["start"] + ts[-1])
    p = OUT / f"chk_{CID}_{n}.jpg"; sheet.save(p)
    print(f"shot {n}: {s['t0']:.1f}-{s['t1']:.1f} chosen row{order.index(s['id']) if s['id'] in order else -1} | words: {words[:80]} | {p}")
