# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Lightweight rules shared by desktop and scheduled gameplay detection."""
import re

MENU_TEXT = re.compile(
    r"\b(?:settings|graphics|controls|keybinds?|inventory|artifacts|character menu|"
    r"pause|resume game|quit to|main menu|connecting|battle pass|equipped|loadout|"
    r"party\s*setup|character\s*selection|select\s*characters?|talents|constellations?|"
    r"confirm\s*lineup|blessing\s*selection|benediction\s*of\s*the\s*abyss|"
    r"select\s*a\s*benediction|effective\s*this\s*(?:floor|chamber)|"
    r"(?:brilliant|fantastical)\s*blessings?|principal\s*cast|"
    r"mystery\s*cache|select\s*a\s*buff|supporting\s*cast|start\s*challenge|"
    r"select\s*(?:an?\s*)?(?:boon|event))\b|loading\.{2,}",
    re.I,
)
GENSHIN_ABYSS = re.compile(
    r"\b(?:spiral\s*abyss|floor\s*(\d+)|chamber\s*\d+|first\s*half|second\s*half|floor\s*cleared|abyssal)\b",
    re.I,
)
GENSHIN_THEATER = re.compile(
    r"\b(?:imaginarium\s*theat(?:er|re)|act\s*(\d+)|performance|"
    r"(?:brilliant|fantastical)\s*blessings?|principal\s*cast|mystery\s*cache)\b",
    re.I,
)
GENSHIN_CHALLENGES = {
    "spiral-abyss": "Spiral Abyss",
    "imaginarium-theater": "Imaginarium Theater",
}
GENSHIN_CHALLENGE_HUD = {
    "spiral-abyss": GENSHIN_ABYSS,
    "imaginarium-theater": GENSHIN_THEATER,
}
PLAYER_DEFEAT = re.compile(r"\b(?:eliminated\s*by|you (?:were|have been) (?:eliminated|killed)|you placed|defeat|no victory|not victorious)\b", re.I)
GAME_RESULTS = {
    "fortnite": (r"\bvictory\s+royale\b",),
    "world war z": (r"\bmission (?:complete|completed|success)\b", r"\b(?:team|mission) victory\b"),
    "genshin impact": (r"\b(?:challenge completed|quest completed|event complete|floor cleared|"
                       r"act cleared|chamber cleared|performance completed)\b",),
}


def visible_text(rows, minimum_confidence):
    return [str(text).strip() for _, text, score in rows or () if score >= minimum_confidence]


def is_menu(lines):
    return any(MENU_TEXT.search(line) for line in lines)


def classify_genshin_challenge(lines):
    matches = {
        kind: {re.sub(r"\s+", "", match.group().casefold()) for line in lines for match in pattern.finditer(line)}
        for kind, pattern in GENSHIN_CHALLENGE_HUD.items()
    }
    abyss = matches["spiral-abyss"]
    theater = matches["imaginarium-theater"]
    explicit_abyss = "spiralabyss" in abyss
    explicit_theater = bool(theater & {"imaginariumtheater", "imaginariumtheatre"})
    if explicit_abyss or explicit_theater:
        if explicit_abyss != explicit_theater:
            return "spiral-abyss" if explicit_abyss else "imaginarium-theater"
        return None
    # Generic floor, act and performance text also appears outside these modes.
    abyss_context = "floorcleared" in abyss or (
        any(cue.startswith(("floor", "chamber")) for cue in abyss)
        and any(cue.startswith("chamber") or cue.endswith("half") for cue in abyss)
        and len(abyss) >= 2
    )
    theater_context = any(cue.startswith(("brilliantblessing", "fantasticalblessing"))
                          or cue in {"principalcast", "mysterycache"} for cue in theater)
    if abyss_context != theater_context:
        return "spiral-abyss" if abyss_context else "imaginarium-theater"
    return None


def game_result(game, lines):
    if is_menu(lines) or any(PLAYER_DEFEAT.search(line) for line in lines):
        return None
    for pattern in GAME_RESULTS.get(game, ()):
        for line in lines:
            match = re.search(pattern, line, re.I)
            if match:
                return match.group().lower()
    return None
