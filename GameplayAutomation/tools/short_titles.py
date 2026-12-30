"""Public YouTube Shorts copy. Never change the media name or its source metadata."""
import hashlib
from math import ceil
from pathlib import Path
import re


GAME_TAGS = {
    "awayout": "AWayOut", "farcry5": "FarCry5", "genshinimpact": "GenshinImpact",
    "deltaforce": "DeltaForce", "worldwarz": "WorldWarZ", "fortnite": "Fortnite",
}


def game_tag(game):
    key = re.sub("[^a-z0-9]", "", game.lower())
    return GAME_TAGS.get(key, re.sub("[^A-Za-z0-9]","",game)[:30] or "Gameplay")


_FORBIDDEN_DELTA = re.compile(
    r"\b(?:operations?|extraction|extract(?:ing|ed)?|loot(?:ing)?|zero\s+dam|layali\s+grove|brakkesh|space\s+city)\b",
    re.I,
)


def format_title(game, hook):
    hook = " ".join(re.sub(r"#\w*","",hook).split())
    if not hook:
        raise ValueError("Empty Short title")
    if game_tag(game)=="DeltaForce" and _FORBIDDEN_DELTA.search(hook):
        raise ValueError("Warfare only")
    if len(hook)>54:
        hook = hook[:55].rsplit(" ",1)[0][:54].rstrip(" ,.-")
    return hook


# Prefer a scene-specific Hindi caption. The remaining rules translate common
# editing cues without exposing a recording path or inventing a score.
HINDI = re.compile(r"\b(bhai|yaar|hum|liye|di|milega|dosti|chala|khelne|hamara|kya|kaise|hai|hain|tha|thi|nahi|kyun|kaun|"
                   r"kisne|kahaan|kahan|kidhar|ka|ki|ke|mein|wala|wali|mera|tu|tum|yeh|ye|"
                   r"mat|karo|karna|gaya|gayi|abhi|toh|bhi|dost|apna|apni|aise|kaisa)\b", re.I)
SCENES = (
    (r"reviv|rescue|bachao", "Pehle dost ko bachayein ya khud ko?"),
    (r"driv|truck|car chase|gaadi", "Gaadi kiske bharose chhod di?"),
    (r"plane|flight|helicopter", "Udaana toh aa gaya, ab utaare kaun?"),
    (r"fishing|fish\b", "Machhli pakadne mein itni mehnat?"),
    (r"stealth|sneak", "Chupke se jaana tha, yaad hai na?"),
    (r"fail|oops|galti", "Bhai, gadbad kahaan ho gayi?"),
    (r"sniper|scope|long shot", "Itni door se nishana kaise lagega?"),
    (r"clutch|last man", "Aakhri pal mein baazi kaise palti?"),
    (r"domain|farming", "Saamaan ke liye kitne chakkar lagaaye?"),
    (r"abyss|challenge", "Is chunauti ko paar kar paayenge?"),
    (r"damage|burst", "Is vaar mein kitna dum hai?"),
    (r"kill|combat|fight|battle", "Is ladaai mein kiski chalegi?"),
)
FALLBACK = (
    "Bhai, ye kya ho gaya?",
    "Tum yahaan hote toh kya karte?",
    "Ab yahaan se niklein kaise?",
    "Is baar kiski chalegi?",
    "Aage jo hua uska andaaza tha?",
)


def _authored_hook(path, data):
    stem = Path(path).stem
    numbered = re.match(r"^\d+[-_ ]+(.+)", stem)
    slug = numbered[1].replace("-", " ").replace("_", " ") if numbered else ""
    original = (data.get("title") or "").split("|")[0].split("#")[0].strip()
    for text in (original, slug):
        if HINDI.search(text) and re.fullmatch(r"[A-Za-z0-9 .,!?':()-]+", text):
            return text
    return None


def scene_title(path, game, metadata=None):
    """Original on-screen hook, also used to recognize older uploads."""
    data = metadata or {}
    stem = Path(path).stem
    number = re.match(r"^(\d+)[-_ ]+", stem)
    slug = re.sub(r"^\d+[-_ ]+", "", stem).replace("-", " ").replace("_", " ")
    original = (data.get("title") or "").split("|")[0].split("#")[0].strip()
    cue = f"{original} {slug} {data.get('mode') or ''}".lower()
    scene = next((hook for pattern, hook in SCENES if re.search(pattern, cue)), None)
    authored = _authored_hook(path, data)
    if authored:
        return format_title(game, authored)
    seed = hashlib.sha256(cue.encode()).digest()[0]
    hook = scene or FALLBACK[seed % len(FALLBACK)]
    if number:
        hook += f" (Kissa {number[1]})"
    return format_title(game, hook)


def _delta_hook(cuts):
    """Use a single fight inside this edit, never the recording-wide full_title."""
    if not isinstance(cuts, list):
        return None
    bursts = []
    untimed = []
    singles = set()
    for cut in cuts:
        if not isinstance(cut, dict):
            continue
        count = cut.get("kill_cues")
        if type(count) is not int or not 1 <= count <= 27:
            continue
        start, end = cut.get("start"), cut.get("end")
        if not all(type(t) in (int, float) for t in (start, end)) or not 0 <= start < end < float("inf"):
            continue
        first, last = cut.get("first_cue"), cut.get("last_cue")
        # Older exports have counts and cut boundaries but no per-hit times.
        if first is None and last is None:
            if count == 1:
                singles.add(start)
            elif (count - 1) * .5 < end - start:
                untimed.append(count)
            continue
        if not all(type(t) in (int, float) for t in (first, last)) or not start <= first <= last < end:
            continue
        span = last - first
        if count == 1:
            if first == last:
                singles.add(start)
            continue
        # delta_force_fights separates cues by >= 0.5s and groups at most 13s.
        if not (count - 1) * .5 <= span <= 13:
            continue
        bursts.append((count, span, first))
    if not bursts:
        if untimed:
            return f"Ek fight mein kill feed pe {max(untimed)} baar mera naam!"
        if len(singles) >= 2:
            return f"{len(singles)} fights, har baar kill feed pe mera naam!"
        return None
    count, span, first = min(bursts, key=lambda b: (-b[0], b[1], b[2]))
    # These are attacker-side feed entries, not proof of a squad wipe or one spray.
    seconds = ceil(span)
    hooks = (
        f"Mera naam {count} baar! Kill feed pe {seconds} second mein?",
        f"Kill feed dekho, {seconds} second mein {count} baar naam aaya!",
        f"{seconds} second mein kill feed pe {count} baar mera naam!",
        f"Kill feed pe {count} baar mera naam, bas {seconds} second mein!",
    )
    return hooks[int(first) % len(hooks)]


def _event_hook(game, data):
    mode = data.get("mode")
    if not isinstance(mode, str):
        return None
    tag = game_tag(game)
    if tag == "DeltaForce" and mode == "kill-montage":
        return _delta_hook(data.get("cuts"))
    ranking = data.get("ranking")
    if not isinstance(ranking, dict):
        return None
    if tag == "GenshinImpact":
        stage = ranking.get("stage")
        if mode == "spiral-abyss" and type(stage) is int and 1 <= stage <= 12:
            return f"Spiral Abyss ke Floor {stage} pe ye fight dekho!"
        if mode == "imaginarium-theater" and type(stage) is int and 1 <= stage <= 10:
            return f"Imaginarium Theater ke Act {stage} mein kya hua?"

    # The original scoring window can be wider than the final Short. Only use
    # its peak when it survived trimming. Never total events across that window.
    start, length, peak = data.get("start"), data.get("length"), ranking.get("peak_seconds")
    if not all(type(t) in (int, float) and 0 <= t < float("inf") for t in (start, length, peak)):
        return None
    if not start <= peak < start + length:
        return None
    if tag == "GenshinImpact" and mode == "verified-damage":
        damage = ranking.get("verified_damage")
        if type(damage) is int and damage > 400_000:
            return f"{damage:,} damage! Ye hit dekha?"
    return {
        ("Fortnite", "victory-royale"): "Victory Royale mil gaya! Aakhri pal dekho",
        ("Fortnite", "elimination-streak"): "Fortnite mein ye elimination dekha?",
        ("Fortnite", "elimination-with-context"): "Fortnite mein ye elimination kaise mila?",
        ("WorldWarZ", "mission-result"): "Zombies ke beech mission poora kar diya!",
        ("GenshinImpact", "quest-complete"): "Genshin mein ye challenge poora ho gaya!",
    }.get((tag, mode))


def public_title(path, game, metadata=None):
    """Prefer authored titles, then the actual gameplay, then the legacy hook."""
    data = metadata or {}
    editorial = data.get("editorial")
    approved = isinstance(editorial, dict) and editorial.get("youtube_title") == data.get("title")
    if data.get("title") and (data.get("manual_short") is True or approved):
        return format_title(game, data["title"])
    hook = _authored_hook(path, data) or _event_hook(game, data)
    return format_title(game, hook) if hook else scene_title(path, game, data)


def _clean_description_lines(raw_text):
    """Strip hashtags outside URLs while preserving intentional paragraph breaks."""
    cleaned_lines = []
    for line in str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        tokens = [
            re.sub(r"#\w*", "", token) if "://" not in token else token
            for token in line.split()
        ]
        line_clean = " ".join(t for t in tokens if t).strip()
        if line_clean:
            cleaned_lines.append(line_clean)
        elif cleaned_lines and cleaned_lines[-1] != "":
            cleaned_lines.append("")
    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()
    return "\n".join(cleaned_lines)


def short_description(path, game, metadata=None, *, coop=False, bgm_credit=None):
    data = metadata or {}
    body = data.get("manual_description") or data.get("description") or ""
    body = _clean_description_lines(body)
    if game_tag(game)=="DeltaForce" and _FORBIDDEN_DELTA.search(body):
        raise ValueError("Warfare only")
    tag = game_tag(game)
    if tag.casefold() in ("hindigaming","shorts","viral","fyp","trending"):
        tag = "Gameplay"
    credit = " ".join((bgm_credit or data.get("bgm_credit") or "").splitlines()).strip()
    footer = f"#{tag} #HindiGaming #Shorts"
    parts = [body[:4500].rstrip()] if body else []
    if credit:
        parts.append(credit[:300])
    parts.append(footer)
    return "\n\n".join(parts)
