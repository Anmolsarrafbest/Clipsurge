# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Cache playable character debuts from the publisher's App Store release notes."""
import json
import re
import time
from urllib.request import urlopen

from .config import DATA

LOOKUP = "https://itunes.apple.com/lookup?id=1517783697&country=us"
SEED = {
    "6.7": ["Sandrone"],
    "7.0": ["Odette", "Alyosha"],
    "7.1": ["Vesna", "Vodyanitsa"],
    "7.2": ["Mitya", "Valeriy"],
}


def release_names(notes):
    match = re.search(
        r"(?:\[New Characters?\]|New Characters?:)\s*(.+?)(?=\[|\n|\s+New [A-Z]|$)",
        notes, re.IGNORECASE,
    )
    if not match:
        return []
    names = [name.strip() for name in match[1].split(",")]
    return [name for name in names if re.fullmatch(r"[A-Za-z][A-Za-z' -]{1,39}", name)]


def roster():
    path = DATA / "genshin-roster.json"
    versions = dict(SEED)
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        versions.update(cached["versions"])
    except (OSError, ValueError, KeyError, TypeError):
        cached = {}
    now = time.time()
    if now - cached.get("checked", 0) >= 5 * 86400:
        try:
            with urlopen(LOOKUP, timeout=4) as response:
                record = json.loads(response.read(1024 * 1024))["results"][0]
            version = tuple(map(int, record["version"].split(".")[:2]))
            names = release_names(record["releaseNotes"])
            if len(version) == 2 and version >= (7, 0) and names:
                versions[".".join(map(str, version))] = names
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            pass
        try:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"checked": now, "versions": versions}), encoding="utf-8")
            temporary.replace(path)
        except OSError:
            pass
    return {name for names in versions.values() for name in names}


def names_in_text(lines, names):
    text = " ".join(lines)
    return sorted({name for name in names if name and re.search(
        r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I,
    )}, key=str.casefold)


def named_title(lines, names, mode):
    found = names_in_text(lines, names)
    if len(found) != 1:
        return None
    if mode in {"story-or-event", "quest-complete"}:
        return f"{found[0]} Story and Quest Highlights | Genshin Impact"
    return f"{found[0]} Party Combat Highlights | Genshin Impact"
