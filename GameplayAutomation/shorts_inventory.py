"""Frozen local footage and visual references for the retention trial."""
import json
import subprocess
import time
from pathlib import Path

import numpy as np

from analytics_feedback import write_json

TRIAL = "retention-v1"
GAMES = ("Genshin Impact", "Delta Force", "Fortnite", "World War Z")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def cached(path, compute):
    if path.exists():
        return read(path)
    result = compute()
    write_json(path, result)
    return result


def sidecar(path):
    metadata = path.parent / "source.json"
    return read(metadata) if metadata.exists() else {}


def freeze(app, root, output, state_dir, state, exclusions, blocked, age):
    """Snapshot once. Use an archive only with an unambiguous continuous source."""
    cache = state_dir / TRIAL
    manifest = cache / "inventory.json"
    if manifest.exists():
        return read(manifest)
    sources, references = {}, set()
    protected = set(blocked)
    excluded = {Path(p).resolve() for p in exclusions}
    manual = state_dir / "manual-shorts-uploads.jsonl"
    manual_rows = [json.loads(line) for line in manual.read_text(encoding="utf-8-sig").splitlines()
                   if line.strip()] if manual.exists() else []
    titles = {r["title"].casefold() for r in manual_rows if r.get("title")}
    published = {r["id"] for r in manual_rows if r.get("id")}
    for row in state.values():
        if not isinstance(row, dict):
            continue
        if row.get("never_upload"):
            protected.add(row.get("fingerprint"))
            if row.get("source_path"):
                excluded.add(Path(row["source_path"]).resolve())
        if row.get("reel") and row.get("video_type") != "long_form_highlight":
            references.add(Path(row["reel"]).resolve())
        if row.get("youtube_id"):
            published.add(row["youtube_id"])

    def add(path, original, game, offset=0):
        if path in excluded or original in excluded or not path.is_file():
            return
        stat = path.stat()
        if time.time() - stat.st_mtime < age:
            return
        fp = app.file_fingerprint(path)
        if fp in protected or fp in sources:
            return
        info = app.media_info(path)
        video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
        duration = float(info["format"]["duration"])
        if not video or duration < 18 or video["width"] * 16 < video["height"] * 9:
            return
        if game == "Delta Force" and video["width"] * 9 != video["height"] * 16:
            return
        sources[fp] = dict(path=str(path), original=str(original), game=game, duration=duration,
                           offset=offset, audio=any(s["codec_type"] == "audio" for s in info["streams"]),
                           version=[stat.st_size, stat.st_mtime_ns])

    for game in GAMES:
        for path in sorted((root / game).rglob("*")):
            if path.suffix.lower() in app.VIDEO_TYPES:
                add(path.resolve(), path.resolve(), game)
    archives = 0
    for directory in (output, app.ROOT / "previews"):
        for path in sorted(directory.rglob("*.mp4")):
            if "Queued Videos" in path.parts or TRIAL in path.parts or "Saved Footage" in path.parts or any("test" in part.lower() or "verification" in part.lower()
                                          for part in path.relative_to(directory).parts[:-1]):
                continue
            archives += 1
            path = path.resolve()
            data = sidecar(path)
            original = Path(data["source"]).resolve() if data.get("source") else None
            game = data.get("game")
            if (game in GAMES and original and original.is_relative_to((root / game).resolve())
                    and not original.exists() and original not in excluded and path not in references
                    and not data.get("cuts") and not data.get("youtube_id") and not data.get("never_upload")
                    and data.get("speed", 1) == 1 and isinstance(data.get("start"), (float, int))
                    and data.get("title", "").casefold() not in titles
                    and len(list(path.parent.glob("*.mp4"))) == 1):
                add(path, original, game, data["start"])
            else:
                references.add(path)
    result = dict(sources=sources, archives=archives, manual_uploads=len(published),
                  references=sorted(str(p) for p in references if p.is_file()))
    write_json(manifest, result)
    return result


def signatures(path, start=0, length=181):
    """Twice per second, compare horizontal edges in the same vertical center crop."""
    raw = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "3", "-ss", str(start),
        "-i", str(path), "-t", str(length), "-an", "-vf",
        "fps=2,crop=min(iw\\,trunc(ih*9/32)*2):ih,scale=9:8:flags=area,format=gray",
        "-threads", "1", "-f", "rawvideo", "-"
    ], timeout=240)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 8, 9)
    bits = np.packbits(frames[:, :, 1:] > frames[:, :, :-1], axis=2)
    return bits.reshape(-1, 8).copy().view(np.uint64).ravel().tolist()


def reference_hashes(app, inventory, cache):
    result = []
    for name in inventory["references"]:
        path = Path(name)
        if not path.is_file():
            continue
        key = app.file_fingerprint(path).split(":")[1]
        def compute():
            info = app.media_info(path)
            if float(info["format"]["duration"]) > 181:
                return []
            return signatures(path)
        try:
            result.extend(cached(cache / "references" / (key + ".json"), compute))
        except subprocess.CalledProcessError:
            print(f"Unreadable reference: {path.name}", flush=True)
    return result


BIT_COUNTS = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)


def duplicate(frames, prior):
    if not prior:
        return False
    history = np.asarray(prior, dtype=np.uint64)
    # Require matches at several different moments, allowing compression noise.
    matches = 0
    for frame in frames[::2]:
        xor = np.bitwise_xor(history, np.uint64(frame))
        distances = BIT_COUNTS[xor.view(np.uint8).reshape(-1, 8)].sum(axis=1)
        if np.any(distances <= 4):
            matches += 1
            if matches >= 3:
                return True
    return False
