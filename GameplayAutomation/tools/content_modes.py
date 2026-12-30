"""Shared Short format. Never use these limits for recordings or long edits."""
from dataclasses import dataclass
from fractions import Fraction
import re

PROFILE = "path-b-v1"

@dataclass(frozen=True)
class Mode:
    name: str
    minimum: int
    target: int
    cap: int
    bed_db: int

COOP = Mode("coop_hindi", 18, 28, 32, -27)
UNIT_COOP = Mode("coop_hindi", 12, 28, 48, -27)
SOLO = Mode("solo_silent", 10, 16, 18, -21)


def mode_for(game, *, voice=False):
    key = re.sub("[^a-z0-9]", "", game.casefold())
    if key in ("awayout", "farcry5") or voice:
        return COOP
    return SOLO


def validate(data, mode):
    v = next(x for x in data["streams"] if x["codec_type"] == "video")
    audio = [x for x in data["streams"] if x["codec_type"] == "audio"]
    fmt = data["format"]
    duration = float(fmt["duration"])
    if (v["width"], v["height"]) != (1080,1920) or Fraction(v["avg_frame_rate"]) != 60:
        raise ValueError("Expected 1080x1920 at 60 fps")
    if not mode.minimum <= duration <= mode.cap or abs(float(v["duration"])-duration) > .08:
        raise ValueError(f"Duration outside {mode.name} limits: {duration:.3f}")
    if len(audio) != 1 or abs(float(audio[0]["duration"])-duration) > .10:
        raise ValueError("Missing or unsynchronized final mix")
    if fmt.get("tags",{}).get("comment") != PROFILE+" "+mode.name:
        raise ValueError("Unapproved or legacy edit")
    return duration
