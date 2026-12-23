"""Render reviewed action-first Shorts locally, outside the frozen retention trial."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import run_gameplay as app


def render_picks(source, plan, output):
    source = source.resolve()
    if app.file_fingerprint(source) != plan["fingerprint"]:
        raise ValueError("Edit plan belongs to a different recording")
    info = app.media_info(source)
    duration = float(info["format"]["duration"])
    audio = any(s["codec_type"] == "audio" for s in info["streams"])
    sessions = [(source, duration, [], audio)]
    used = []
    for pick in plan["shorts"]:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", pick["name"]):
            raise ValueError("Use lowercase words separated by hyphens")
        cuts = [dict(c, source=0) for c in pick["cuts"]]
        for cut in cuts:
            start, end = cut["start"], cut["end"]
            if not 0 <= start <= cut["cue"] < end <= duration:
                raise ValueError("Cue outside the selected footage")
            if any(start < b and end > a for a, b in used):
                raise ValueError("Repeated footage in plan")
            used.append((start, end))
        if not 18 <= app.delta_pair.length(cuts) <= 25 or cuts[0]["cue"] - cuts[0]["start"] > 1:
            raise ValueError("Aim for 18–25 seconds with action in the first second")
        target = output / pick["name"]
        if target.exists():
            raise FileExistsError(target)
        output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output) as tmp:
            folder = Path(tmp) / pick["name"]
            video = folder / (pick["name"] + ".mp4")
            app.delta_pair.render(sessions, cuts, video, True, standalone=True)
            check = app.media_info(video)
            length = float(check["format"]["duration"])
            if (abs(length - app.delta_pair.length(cuts)) > .1 or
                    not any(s.get("width") == 1080 and s.get("height") == 1920 for s in check["streams"]) or
                    audio and not any(s["codec_type"] == "audio" for s in check["streams"])):
                raise ValueError("Incomplete export")
            first = cuts[0]
            metadata = app.cut_metadata(first["start"], cue=first["cue"], variant="action-first")
            metadata["payoff_offset"] = round(app.delta_pair.length(cuts[:-1]) +
                                              cuts[-1]["cue"] - cuts[-1]["start"], 3)
            if any(c.get("show_health") for c in cuts):
                metadata["crop_mode"] = "centered-9:16-with-health"
            if any(c.get("wide") for c in cuts):
                metadata["crop_mode"] = "wide-action-in-9:16"
            app.analytics_feedback.write_json(folder / "source.json", dict(
                source=str(source), game="Delta Force", title=pick["title"], mode="kill-montage",
                start=first["start"], cuts=cuts, length=length, **metadata))
            folder.rename(target)
            print(target / video.name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("plan", type=Path)
    args = parser.parse_args()
    output = app.ROOT.parent / "exports" / "Delta-Force" / "Shorts" / date.today().isoformat()
    with app.media_worker():
        render_picks(args.source, json.loads(args.plan.read_text("utf-8")), output)
