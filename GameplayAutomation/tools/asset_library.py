"""Deterministic auto-loader for modular sounds and transitions under assets/."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
SOUNDS = ASSETS / "sounds"
TRANSITIONS = ASSETS / "transitions"
DEFAULT_HISTORY = ROOT / "data" / "cache" / "asset_history.json"
AUDIO_EXTS = {".wav", ".mp3", ".ogg"}
TRANSITION_EXTS = {".mov", ".webm", ".mp4", ".json"}
OVERLAY_EXTS = {".mov", ".webm"}
LUMA_EXTS = {".mp4", ".mov"}
SFX_CATEGORIES = ("impact", "comedy", "ui", "transitions")
VALID_SFX_CUES = {
    "vine_boom",
    "thud",
    "dramatic_hit",
    "bonk",
    "record_scratch",
    "fail",
    "tabla",
    "sitar",
    "dhol",
    "pop",
    "click",
    "bell",
    "whoosh",
    "swoosh",
    "glitch",
    "funny",
    "windows_error",
}


def _sorted_files(folder: Path, exts: set[str]) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts),
        key=lambda p: p.name.lower(),
    )


def _load_history(history_path: Path | None = None) -> dict:
    path = Path(history_path) if history_path is not None else DEFAULT_HISTORY
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_history(history: dict, history_path: Path | None = None) -> None:
    path = Path(history_path) if history_path is not None else DEFAULT_HISTORY
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _pick_with_rotation(
    files: list[Path],
    bucket_key: str,
    *,
    seed: str = "",
    history_path: Path | None = None,
    record_history: bool = True,
) -> Path | None:
    if not files:
        return None
    if len(files) == 1:
        chosen = files[0]
    else:
        history = _load_history(history_path)
        last_name = str(history.get(bucket_key) or "")
        pool = [p for p in files if p.name != last_name] or files
        if seed:
            idx = hashlib.sha256(seed.encode("utf-8")).digest()[0] % len(pool)
        else:
            idx = 0
        chosen = pool[idx]
    if record_history:
        history = _load_history(history_path)
        history[bucket_key] = chosen.name
        _save_history(history, history_path)
    return chosen


def _pick_deterministic(files: list[Path], seed: str = "") -> Path | None:
    if not files:
        return None
    if len(files) == 1 or not seed:
        return files[0]
    idx = hashlib.sha256(seed.encode("utf-8")).digest()[0] % len(files)
    return files[idx]


def _match_cue_files(files: list[Path], cue: str) -> list[Path]:
    """Match LLM cue hints against filenames cleanly (exact substring, compact, or token match)."""
    norm = str(cue or "").strip().lower()
    if not norm:
        return []
    compact = norm.replace("_", "").replace("-", "").replace(" ", "")
    exact = [p for p in files if norm in p.stem.lower() or compact in p.stem.lower().replace("_", "").replace("-", "")]
    if exact:
        return exact
    tokens = [tok for tok in norm.replace("-", "_").split("_") if len(tok) >= 3]
    if not tokens:
        return []
    return [p for p in files if any(tok in p.stem.lower() for tok in tokens)]


def list_bgm(bucket: str, *, sounds_dir: Path | None = None) -> list[Path]:
    base = Path(sounds_dir) if sounds_dir is not None else SOUNDS
    return _sorted_files(base / "bgm" / bucket, AUDIO_EXTS)


def pick_bgm(
    mode,
    *,
    seed: str = "",
    sounds_dir: Path | None = None,
    fallback_state_dir: Path | None = None,
    history_path: Path | None = None,
    record_history: bool = True,
) -> Path | None:
    mode_name = mode.name if hasattr(mode, "name") else str(mode)
    bucket = "comedy" if mode_name == "coop_hindi" else "action"
    chosen = _pick_with_rotation(
        list_bgm(bucket, sounds_dir=sounds_dir),
        f"bgm:{bucket}",
        seed=seed or mode_name,
        history_path=history_path,
        record_history=record_history,
    )
    if chosen is not None:
        return chosen
    if fallback_state_dir is not None:
        legacy = Path(fallback_state_dir) / f"{mode_name}.wav"
        if legacy.is_file():
            return legacy
    return None


def bgm_credit(bgm_path: Path | None, *, sounds_dir: Path | None = None) -> str | None:
    """Return 1-line CC-BY attribution from assets/sounds/bgm/credits.json if present."""
    if not bgm_path:
        return None
    base = Path(sounds_dir) if sounds_dir is not None else SOUNDS
    credits_file = base / "bgm" / "credits.json"
    if not credits_file.is_file():
        return None
    try:
        table = json.loads(credits_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(table, dict):
        return None
    bgm = Path(bgm_path)
    candidates = [bgm.name]
    try:
        candidates.append(bgm.resolve().relative_to((base / "bgm").resolve()).as_posix())
    except ValueError:
        pass
    for key in candidates:
        val = table.get(key)
        if isinstance(val, str) and val.strip():
            return " ".join(val.splitlines()).strip()
    return None


def list_sfx(category: str, *, sounds_dir: Path | None = None) -> list[Path]:
    if category not in SFX_CATEGORIES:
        return []
    base = Path(sounds_dir) if sounds_dir is not None else SOUNDS
    return _sorted_files(base / "sfx" / category, AUDIO_EXTS)


def pick_sfx(
    category: str,
    cue: str = "",
    *,
    seed: str = "",
    sounds_dir: Path | None = None,
    history_path: Path | None = None,
    record_history: bool = True,
) -> Path | None:
    files = list_sfx(category, sounds_dir=sounds_dir)
    if not files:
        return None
    matched = _match_cue_files(files, cue) if cue else []
    pool = matched or files
    return _pick_with_rotation(
        pool,
        f"sfx:{category}",
        seed=seed or f"{category}:{cue}",
        history_path=history_path,
        record_history=record_history,
    )


def list_transitions(kind: str, *, transitions_dir: Path | None = None) -> list[Path]:
    base = Path(transitions_dir) if transitions_dir is not None else TRANSITIONS
    exts = {
        "motion_graphics": OVERLAY_EXTS,
        "luma_mattes": LUMA_EXTS,
        "presets": {".json"},
    }.get(kind, TRANSITION_EXTS)
    return _sorted_files(base / kind, exts)


def pick_transition(style: str, *, seed: str = "", transitions_dir: Path | None = None) -> dict | None:
    """Resolve a transition asset descriptor or return None to fall back to a hard cut."""
    if not style or style == "hard_cut":
        return None
    if style == "motion_overlay":
        overlay = _pick_deterministic(list_transitions("motion_graphics", transitions_dir=transitions_dir), seed or style)
        if overlay is not None:
            return {"kind": "motion_overlay", "path": overlay, "duration": 0.4}
    luma = _pick_deterministic(list_transitions("luma_mattes", transitions_dir=transitions_dir), seed or style)
    if luma is not None and style in {"whip", "glitch_clean", "motion_overlay"}:
        return {"kind": "luma_matte", "path": luma, "duration": 0.4}
    overlay = _pick_deterministic(list_transitions("motion_graphics", transitions_dir=transitions_dir), seed or style)
    if overlay is not None:
        return {"kind": "motion_overlay", "path": overlay, "duration": 0.4}
    presets = list_transitions("presets", transitions_dir=transitions_dir)
    matching = [p for p in presets if style.lower() in p.stem.lower()]
    preset = _pick_deterministic(matching or presets, seed or style)
    if preset is not None:
        try:
            data = json.loads(preset.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {"kind": "preset", "path": preset, "data": data, "duration": min(0.5, float(data.get("duration", 0.35)))}
        except (OSError, ValueError):
            return None
    return None
