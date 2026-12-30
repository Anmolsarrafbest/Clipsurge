"""Timed Roman Hindi (Hinglish) overlays. Never renders Devanagari script or bottom 30% text."""
from math import ceil
import re

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

_WORD_OVERRIDES = {
    "भाई": "bhai", "भई": "bhai", "क्या": "kya", "नहीं": "nahi", "नही": "nahi",
    "है": "hai", "हैं": "hain", "हूँ": "hoon", "हूं": "hoon", "में": "mein",
    "मैं": "main", "गाड़ी": "gaadi", "गाडी": "gaadi", "गरी": "gaadi", "चलो": "chalo",
    "देख": "dekh", "देखो": "dekho", "भाग": "bhaag", "भागो": "bhaago", "रुक": "ruk",
    "रुको": "ruko", "यार": "yaar", "अरे": "are", "कैसे": "kaise", "क्यों": "kyun",
    "कौन": "kaun", "बंद": "band", "जल्दी": "jaldi", "आवाज": "aawaz", "आवाज़": "aawaz",
    "अवाज": "aawaz", "तो": "toh", "भी": "bhi", "था": "tha", "थी": "thi", "थे": "the",
    "हो": "ho", "गया": "gaya", "गई": "gayi", "गयी": "gayi", "गये": "gaye", "और": "aur",
    "कर": "kar", "करो": "karo", "रहा": "raha", "रही": "rahi", "रहे": "rahe",
    "तुम": "tum", "तू": "tu", "तेरा": "tera", "तेरे": "tere", "मेरा": "mera", "मेरे": "mere",
    "हम": "hum", "यह": "yeh", "ये": "yeh", "वह": "woh", "वो": "woh", "बहुत": "bahut",
    "अच्छा": "achha", "ठीक": "theek", "मार": "maar", "मर": "mar", "बच": "bach",
    "पता": "pata", "किधर": "kidhar", "कहाँ": "kahan", "कहां": "kahan", "यहाँ": "yahan",
    "यहां": "yahan", "वहाँ": "wahan", "वहां": "wahan", "सब": "sab", "कुछ": "kuch",
    "मजा": "maza", "मज़ा": "maza", "सीन": "scene", "गेम": "game", "शॉर्ट": "short",
    "ड्राइव": "drive", "ऑटो": "auto", "मोड": "mode", "मैप": "map", "इंटरनेट": "internet",
    "लॉबी": "lobby", "अब": "ab", "अभी": "abhi", "मत": "mat", "दोस्त": "dost",
    "साथ": "saath", "पहले": "pehle", "पीछे": "peeche", "आगे": "aage", "ऊपर": "upar",
    "नीचे": "neeche", "इधर": "idhar", "उधर": "udhar", "चल": "chal", "आजा": "aaja",
    "छोड़": "chhod", "खोल": "khol", "खोलो": "kholo", "मिल": "mil", "मिलेगा": "milega",
}

_INDEP_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
}
_MATRAS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}
_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
}
_NUKTA_MAP = {
    "क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "d", "ढ": "dh", "फ": "f",
}
_DIGITS = str.maketrans("०१२३४५६७८९।", "0123456789.")


def _translit_word(word: str) -> str:
    if not _DEVANAGARI_RE.search(word):
        return word
    lead = ""
    trail = ""
    while word and not _DEVANAGARI_RE.match(word[0]):
        lead += word[0]
        word = word[1:]
    while word and not _DEVANAGARI_RE.match(word[-1]):
        trail = word[-1] + trail
        word = word[:-1]
    if not word:
        return lead + trail
    override = _WORD_OVERRIDES.get(word)
    if override:
        return lead + override + trail

    chars = list(word.translate(_DIGITS))
    out = []
    n = len(chars)
    i = 0
    while i < n:
        ch = chars[i]
        if ch in _INDEP_VOWELS:
            out.append(_INDEP_VOWELS[ch])
            i += 1
        elif ch in _CONSONANTS:
            cons = _CONSONANTS[ch]
            if i + 1 < n and chars[i + 1] == "़":
                cons = _NUKTA_MAP.get(ch, cons)
                i += 1
            nxt = chars[i + 1] if i + 1 < n else ""
            if nxt == "्":
                out.append(cons)
                i += 2
            elif nxt in _MATRAS:
                out.append(cons + _MATRAS[nxt])
                i += 2
            elif i == n - 1:
                # Hindi schwa deletion at word end.
                out.append(cons)
                i += 1
            else:
                out.append(cons + "a")
                i += 1
        elif ch in _MATRAS:
            out.append(_MATRAS[ch])
            i += 1
        elif ch in ("ं", "ँ"):
            out.append("n")
            i += 1
        elif ch == "ः":
            out.append("h")
            i += 1
        elif ch in ("्", "़"):
            i += 1
        else:
            out.append(ch)
            i += 1
    return lead + "".join(out) + trail


_NON_ASCII_RE = re.compile(r"[^\x20-\x7E]+")
_URDU_RE = re.compile(r"[\u0600-\u06FF]")
_URDU_WORD_OVERRIDES = {
    "\u062e\u0637\u0631\u0646\u0627\u06a9": "khatarnak",
    "بھائی": "bhai", "بھائ": "bhai", "دیکھ": "dekh", "دیکھو": "dekho",
    "یار": "yaar", "ارے": "are", "کیا": "kya", "نہیں": "nahi", "ہے": "hai",
    "ہیں": "hain", "میں": "mein", "گاڑی": "gaadi", "بھاگ": "bhaag",
    "بھاگو": "bhaago", "رکو": "ruko", "رک": "ruk", "چلو": "chalo",
    "ابے": "abey", "مذاق": "mazaak", "پھر": "phir", "ابھی": "abhi",
    "تو": "toh", "یہ": "yeh", "وہ": "woh", "تھا": "tha", "گیا": "gaya",
    "گئی": "gayi", "ہو": "ho", "کر": "kar", "کرو": "karo", "ہم": "hum",
    "تم": "tum", "بہت": "bahut", "اچھا": "achha", "ٹھیک": "theek",
    "صحیح": "sahi", "غلط": "galat", "مسئلہ": "masla", "یا": "ya",
    "ایک": "ek", "یک": "ek",
}
_URDU_CHAR_MAP = {
    "ا": "a", "آ": "aa", "أ": "a", "إ": "i", "ب": "b", "پ": "p",
    "ت": "t", "ٹ": "t", "ث": "s", "ج": "j", "چ": "ch", "ح": "h",
    "خ": "kh", "د": "d", "ڈ": "d", "ذ": "z", "ر": "r", "ڑ": "r",
    "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s", "ض": "z",
    "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q",
    "ک": "k", "ك": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n",
    "ں": "n", "و": "o", "ہ": "h", "ھ": "h", "ۃ": "t", "ة": "t",
    "ء": "", "ی": "i", "ي": "i", "ے": "e", "ئ": "i", "ؤ": "o",
    "َ": "a", "ِ": "i", "ُ": "u", "ّ": "", "ْ": "", "ً": "n",
}


def _translit_urdu_word(word: str) -> str:
    if not _URDU_RE.search(word):
        return word
    # Handle mixed Latin+Urdu tokens (e.g. "dیک" -> "d" + "ek").
    parts = re.split(r"([\u0600-\u06FF]+)", word)
    out = []
    for part in parts:
        if not part:
            continue
        if not _URDU_RE.search(part):
            out.append(part)
            continue
        if part in _URDU_WORD_OVERRIDES:
            out.append(_URDU_WORD_OVERRIDES[part])
            continue
        out.append("".join(_URDU_CHAR_MAP.get(ch, ch) for ch in part))
    return "".join(out)


def sanitize_ascii_roman(text: str) -> str:
    """Transliterate ALL Devanagari & Urdu/Perso-Arabic tokens to Roman, THEN strip remaining non-ASCII."""
    raw = str(text or "")
    # Step 1: transliterate Devanagari -> Roman
    raw = to_roman(raw)
    # Step 2: transliterate Urdu/Perso-Arabic -> phonetic Roman (never drop Urdu words)
    if _URDU_RE.search(raw):
        raw = " ".join(_translit_urdu_word(w) for w in raw.split())
    # Step 3: safety net — strip any leftover non-ASCII glyphs (broken RTL, stray symbols)
    cleaned = _NON_ASCII_RE.sub(" ", raw)
    return " ".join(cleaned.split())


def to_roman(text: str) -> str:
    """Convert any Devanagari Hindi text to natural Roman script (English alphabet)."""
    raw = str(text or "")
    if not _DEVANAGARI_RE.search(raw):
        return raw
    raw = raw.translate(_DIGITS)
    return " ".join(_translit_word(w) for w in raw.split())


def chunks(text):
    words = sanitize_ascii_roman(text).split()
    if not words:
        return []
    if len(words) == 1:
        return words
    n = ceil(len(words) / 4)
    return [" ".join(words[i * len(words) // n:(i + 1) * len(words) // n]) for i in range(n)]


def stamp(t):
    s, cs = divmod(round(t * 100), 100)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}.{cs:02d}"


def subtitles(path, headline, captions, seconds, *, solo=False):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,Arial,90,&H0046FFCE,&H00FFFFFF,&H000C1019,&H70000000,-1,0,0,0,100,100,0,0,1,6,3,5,0,0,0,1
Style: Pop,Arial,76,&H00FFFFFF,&H00FFFFFF,&H000C1019,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    def line(start, end, kind, text, pos, size, color):
        text = re.sub(r"[{}\\\r\n]", "", sanitize_ascii_roman(text))
        if not text:
            return ""
        size = min(size, int(1280 / max(1, len(text))))
        fx = r"\fscx92\fscy92\t(0,75,\fscx100\fscy100)" if kind == "Pop" else ""
        return (f"Dialogue: 0,{stamp(start)},{stamp(end)},{kind},,0,0,0,,"
                f"{{\\pos({pos})\\fs{size}\\c&H{color}&{fx}}}{text}\n")
    # Show top hook only during the opening 0.0s-3.5s so it never blocks the HUD all video.
    hook_end = min(float(seconds), 3.5)
    text = header + line(0, hook_end, "Hook", sanitize_ascii_roman(headline).upper(), "530,165" if solo else "540,165", 98, "46FFCE")
    for start, end, speaker, msg in captions:
        if "BEEP" in msg.upper():
            continue
        parts = chunks(msg)
        for i, part in enumerate(parts):
            a, b = (start + (end - start) * j / len(parts) for j in (i, i + 1))
            text += line(a, b, "Pop", part, "495,1240", 80, ["FFFFFF", "61D6FF", "F5E354"][speaker])
    path.write_text(text, encoding="utf8")
