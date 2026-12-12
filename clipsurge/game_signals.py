# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Lightweight rules shared by desktop and scheduled gameplay detection."""
import re

MENU_TEXT = re.compile(
    r"\b(?:settings|graphics|controls|keybinds?|inventory|artifacts|character menu|"
    r"pause|resume game|quit to|main menu|connecting|battle pass|equipped|loadout)\b|loading\.{2,}",
    re.I,
)
PLAYER_DEFEAT = re.compile(r"\b(?:eliminated\s*by|you (?:were|have been) (?:eliminated|killed)|you placed|defeat|no victory|not victorious)\b", re.I)
GAME_RESULTS = {
    "fortnite": (r"\bvictory\s+royale\b",),
    "world war z": (r"\bmission (?:complete|completed|success)\b", r"\b(?:team|mission) victory\b"),
    "genshin impact": (r"\b(?:challenge completed|quest completed|event complete|floor cleared)\b",),
}


def visible_text(rows, minimum_confidence):
    return [str(text).strip() for _, text, score in rows or () if score >= minimum_confidence]


def is_menu(lines):
    return any(MENU_TEXT.search(line) for line in lines)


def game_result(game, lines):
    if is_menu(lines) or any(PLAYER_DEFEAT.search(line) for line in lines):
        return None
    for pattern in GAME_RESULTS.get(game, ()):
        for line in lines:
            match = re.search(pattern, line, re.I)
            if match:
                return match.group().lower()
    return None
