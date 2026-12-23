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
    return GAME_TAGS.get(key, "HindiGaming")


def format_title(game, hook, tag):
    """Reserve space for the hashtags before trimming the headline at a word break."""
    suffix = f" #{game_tag(game)} #{tag} #Shorts"
    hook = " ".join(hook.split())
    if not re.fullmatch(r"[A-Za-z0-9]+", tag) or not re.fullmatch(r"[A-Za-z0-9 .,!?':()-]+", hook):
        raise ValueError("Invalid Roman Hindi headline or hashtag")
    limit = 100 - len(suffix)
    if limit < 20:
        raise ValueError("Hashtag too long")
    if len(hook) > limit:
        hook = hook[:limit + 1].rsplit(" ", 1)[0][:limit].rstrip(" ,.-")
    return hook + suffix


# Prefer a scene-specific Hindi caption. The remaining rules translate common
# editing cues without exposing a recording path or inventing a score.
HINDI = re.compile(r"\b(bhai|yaar|hum|hamara|kya|kaise|hai|hain|tha|thi|nahi|kyun|kaun|"
                   r"kisne|kahaan|kahan|kidhar|ka|ki|ke|mein|wala|wali|mera|tu|tum|yeh|ye|"
                   r"mat|karo|karna|gaya|gayi|abhi|toh|bhi|dost|apna|apni|aise|kaisa)\b", re.I)
SCENES = (
    (r"reviv|rescue|bachao", "Pehle dost ko bachayein ya khud ko?", "Dosti"),
    (r"driv|truck|car chase|gaadi", "Gaadi kiske bharose chhod di?", "DesiJugaad"),
    (r"plane|flight|helicopter", "Udaana toh aa gaya, ab utaare kaun?", "HawaMein"),
    (r"fishing|fish\b", "Machhli pakadne mein itni mehnat?", "DesiMasti"),
    (r"stealth|sneak", "Chupke se jaana tha, yaad hai na?", "ChupkeSe"),
    (r"fail|oops|galti", "Bhai, gadbad kahaan ho gayi?", "KyaKarDiya"),
    (r"sniper|scope|long shot", "Itni door se nishana kaise lagega?", "Nishana"),
    (r"clutch|last man", "Aakhri pal mein baazi kaise palti?", "BaaziPalatGayi"),
    (r"domain|farming", "Saamaan ke liye kitne chakkar lagaaye?", "Mehnat"),
    (r"abyss|challenge", "Is chunauti ko paar kar paayenge?", "KhelKaMaza"),
    (r"damage|burst", "Is vaar mein kitna dum hai?", "Zabardast"),
    (r"kill|combat|fight|battle", "Is ladaai mein kiski chalegi?", "Muqabla"),
)
FALLBACK = (
    ("Bhai, ye kya ho gaya?", "DesiMasti"),
    ("Tum yahaan hote toh kya karte?", "BataoBhai"),
    ("Ab yahaan se niklein kaise?", "DesiJugaad"),
    ("Is baar kiski chalegi?", "KhelKaMaza"),
    ("Aage jo hua uska andaaza tha?", "KyaHua"),
)


def public_title(path, game, metadata=None):
    data = metadata or {}
    stem = Path(path).stem
    number = re.match(r"^(\d+)[-_ ]+", stem)
    slug = re.sub(r"^\d+[-_ ]+", "", stem).replace("-", " ").replace("_", " ")
    original = (data.get("title") or "").split("|")[0].split("#")[0].strip()
    cue = f"{original} {slug} {data.get('mode') or ''}".lower()
    scene = next(((hook, tag) for pattern, hook, tag in SCENES if re.search(pattern, cue)), None)
    for text in (original, slug if number else ""):
        if HINDI.search(text) and re.fullmatch(r"[A-Za-z0-9 .,!?':()-]+", text):
            return format_title(game, text, scene[1] if scene else "DesiMasti")
    seed = hashlib.sha256(cue.encode()).digest()[0]
    hook, tag = scene or FALLBACK[seed % len(FALLBACK)]
    if number:
        hook += f" (Kissa {number[1]})"
    return format_title(game, hook, tag)
