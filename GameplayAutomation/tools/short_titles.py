"""Public YouTube Shorts copy. Never change the media name or its source metadata."""
import hashlib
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


def public_title(path, game, metadata=None):
    data = metadata or {}
    stem = Path(path).stem
    number = re.match(r"^(\d+)[-_ ]+", stem)
    slug = re.sub(r"^\d+[-_ ]+", "", stem).replace("-", " ").replace("_", " ")
    original = (data.get("title") or "").split("|")[0].split("#")[0].strip()
    cue = f"{original} {slug} {data.get('mode') or ''}".lower()
    scene = next((hook for pattern, hook in SCENES if re.search(pattern, cue)), None)
    for text in (original, slug if number else ""):
        if HINDI.search(text) and re.fullmatch(r"[A-Za-z0-9 .,!?':()-]+", text):
            return format_title(game, text)
    seed = hashlib.sha256(cue.encode()).digest()[0]
    hook = scene or FALLBACK[seed % len(FALLBACK)]
    if number:
        hook += f" (Kissa {number[1]})"
    return format_title(game, hook)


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
