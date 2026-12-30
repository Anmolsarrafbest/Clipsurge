# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Root .env loader and typed configuration getters (never logs or prints secrets)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
_LOADED = False


def _fallback_parse_env(path: Path) -> None:
    """Zero-dependency .env parser that never overrides already-set OS env vars."""
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        os.environ[key] = val


def load_env(path: Path | None = None, *, force: bool = False) -> Path:
    """Load root .env into os.environ without overriding already-set OS env vars."""
    global _LOADED
    target = Path(path) if path is not None else ENV_FILE
    if _LOADED and not force and path is None:
        return target
    if target.is_file():
        try:
            from dotenv import load_dotenv
            load_dotenv(target, override=False)
        except Exception:
            _fallback_parse_env(target)
    if path is None:
        _LOADED = True
    return target


def _as_bool(name: str, default: bool) -> bool:
    load_env()
    val = os.environ.get(name)
    if val is None or not val.strip():
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(name: str, default: int, *, minimum: int = 0) -> int:
    load_env()
    val = os.environ.get(name)
    if val is None or not val.strip():
        return default
    try:
        parsed = int(val.strip())
    except ValueError:
        return default
    return max(minimum, parsed)


def _as_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    load_env()
    val = os.environ.get(name)
    if val is None or not val.strip():
        return default
    try:
        parsed = float(val.strip())
    except ValueError:
        return default
    return max(minimum, parsed)


def _as_str(name: str, default: str = "") -> str:
    load_env()
    val = os.environ.get(name)
    return val.strip() if val is not None else default


def head_shorts_editor_llm(default: bool = False) -> bool:
    return _as_bool("HEAD_SHORTS_EDITOR_LLM", default)


def visual_review_mode() -> str:
    mode = _as_str("VISUAL_REVIEW_MODE", "api").lower()
    return mode if mode in {"api", "export"} else "api"


def llm_base_url() -> str:
    return _as_str("LLM_BASE_URL", "")


def llm_api_key() -> str:
    return _as_str("LLM_API_KEY", "")


def llm_model(role: str = "rating") -> str:
    chain = llm_model_fallback_chain(role)
    if chain:
        return chain[0]
    key = {
        "rating": "LLM_MODEL_RATING",
        "vision": "LLM_MODEL_VISION",
        "search": "LLM_MODEL_SEARCH",
    }.get(role, "LLM_MODEL_RATING")
    val = _as_str(key, "")
    if not val and role != "rating":
        val = _as_str("LLM_MODEL_RATING", "")
    return val


def llm_model_fallback_chain(role: str = "rating") -> list[str]:
    """Return ordered deduplicated fallback chain from LLM_MODEL_FALLBACK_CHAIN (or [role_model])."""
    raw = _as_str("LLM_MODEL_FALLBACK_CHAIN", "")
    models = []
    if raw:
        for item in raw.split(","):
            m = item.strip()
            if m and m not in models:
                models.append(m)
    if models:
        return models
    key = {
        "rating": "LLM_MODEL_RATING",
        "vision": "LLM_MODEL_VISION",
        "search": "LLM_MODEL_SEARCH",
    }.get(role, "LLM_MODEL_RATING")
    val = _as_str(key, "") or (_as_str("LLM_MODEL_RATING", "") if role != "rating" else "")
    return [val] if val else []


def llm_timeout_sec(default: int = 30) -> int:
    return _as_int("LLM_TIMEOUT_SEC", default, minimum=1)


def llm_max_requests_per_run(default: int = 60) -> int:
    return _as_int("LLM_MAX_REQUESTS_PER_RUN", default, minimum=1)


def max_llm_candidates_per_video(default: int = 10) -> int:
    return _as_int("MAX_LLM_CANDIDATES_PER_VIDEO", default, minimum=1)


def target_shorts_per_video(default: int = 0) -> int:
    return _as_int("TARGET_SHORTS_PER_VIDEO", default, minimum=0)


def llm_send_contact_sheet(default: bool = True) -> bool:
    return _as_bool("LLM_SEND_CONTACT_SHEET", default)


def llm_outage_fallback(default: str = "classic") -> str:
    val = _as_str("LLM_OUTAGE_FALLBACK", default).lower()
    return val if val in {"classic", "skip"} else default


def llm_fallback_on_429(default: bool = False) -> bool:
    return _as_bool("LLM_FALLBACK_ON_429", default)


def max_shorts_per_day(default: int = 1) -> int:
    return _as_int("MAX_SHORTS_PER_DAY", default, minimum=1)


def demucs_cleanup_enabled(default: bool = True) -> bool:
    return _as_bool("ENABLE_TRACK1_DEMUCS_CLEANUP", default)


def llm_settings() -> dict:
    """Return non-secret summary + key-present boolean for safe diagnostics."""
    return {
        "head_shorts_editor_llm": head_shorts_editor_llm(),
        "visual_review_mode": visual_review_mode(),
        "base_url": llm_base_url(),
        "has_api_key": bool(llm_api_key()),
        "models": {
            "rating": llm_model("rating"),
            "vision": llm_model("vision"),
            "search": llm_model("search"),
        },
        "fallback_chain": llm_model_fallback_chain("vision"),
        "timeout_sec": llm_timeout_sec(),
        "max_requests_per_run": llm_max_requests_per_run(),
        "send_contact_sheet": llm_send_contact_sheet(),
        "outage_fallback": llm_outage_fallback(),
        "fallback_on_429": llm_fallback_on_429(),
    }


def upload_window_cutoff_ist(default: str = "20:10") -> str:
    val = _as_str("UPLOAD_WINDOW_CUTOFF_IST", default)
    return val or default


def upload_plan_speed_mbps(default: float = 30.0) -> float:
    return _as_float("UPLOAD_PLAN_SPEED_MBPS", default, minimum=0.5)


def upload_effective_efficiency(default: float = 0.80) -> float:
    val = _as_float("UPLOAD_EFFECTIVE_EFFICIENCY", default, minimum=0.1)
    return min(1.0, val)


def upload_safety_buffer_seconds(default: int = 120) -> int:
    return _as_int("UPLOAD_SAFETY_BUFFER_SECONDS", default, minimum=0)


def longform_schedule_gap_days(default: int = 3) -> int:
    return _as_int("LONGFORM_SCHEDULE_GAP_DAYS", default, minimum=1)


def whisper_model(default: str = "large-v3-turbo") -> str:
    return _as_str("WHISPER_MODEL", default) or default


def whisper_compute_type(default: str = "int8_float16") -> str:
    return _as_str("WHISPER_COMPUTE_TYPE", default) or default


def whisper_fallback_model(default: str = "small") -> str:
    return _as_str("WHISPER_FALLBACK_MODEL", default) or default


def whisper_fallback_compute_type(default: str = "int8") -> str:
    return _as_str("WHISPER_FALLBACK_COMPUTE_TYPE", default) or default


def attach_mic_audio_to_llm(default: bool = True) -> bool:
    return _as_bool("ATTACH_MIC_AUDIO_TO_LLM", default)


def short_min_seconds(default: float = 12.0) -> float:
    return _as_float("SHORT_MIN_SECONDS", default, minimum=1.0)


def short_soft_min_seconds(default: float = 20.0) -> float:
    return _as_float("SHORT_SOFT_MIN_SECONDS", default, minimum=1.0)


def short_ideal_max_seconds(default: float = 38.0) -> float:
    return _as_float("SHORT_IDEAL_MAX_SECONDS", default, minimum=5.0)


def short_hard_max_seconds(default: float = 45.0) -> float:
    return _as_float("SHORT_HARD_MAX_SECONDS", default, minimum=10.0)


def max_discovered_candidates(default: int = 25) -> int:
    return _as_int("MAX_DISCOVERED_CANDIDATES", default, minimum=1)


def moment_score_threshold(default: float = 1.1) -> float:
    return _as_float("MOMENT_SCORE_THRESHOLD", default, minimum=0.0)


def triage_batch_size(default: int = 1) -> int:
    return _as_int("TRIAGE_BATCH_SIZE", default, minimum=1)


def triage_min_score(default: int = 5) -> int:
    return _as_int("TRIAGE_MIN_SCORE", default, minimum=0)


def short_queue_expire_days(default: int = 21) -> int:
    return _as_int("SHORT_QUEUE_EXPIRE_DAYS", default, minimum=1)


def short_queue_keep_min_score(default: int = 8) -> int:
    return _as_int("SHORT_QUEUE_KEEP_MIN_SCORE", default, minimum=0)


def use_yamnet_onnx(default: bool = False) -> bool:
    return _as_bool("USE_YAMNET_ONNX", default)


def enable_longform_condenser(default: bool = True) -> bool:
    return _as_bool("ENABLE_LONGFORM_CONDENSER", default)


def longform_story_games(default: str = "Far Cry 5,A Way Out") -> list[str]:
    raw = _as_str("LONGFORM_STORY_GAMES", default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def longform_action_threshold(default: float = 0.5) -> float:
    return _as_float("LONGFORM_ACTION_THRESHOLD", default, minimum=0.0)


def longform_min_skip_gap(default: int = 8) -> int:
    return _as_int("LONGFORM_MIN_SKIP_GAP", default, minimum=0)


def longform_min_keep_span(default: int = 4) -> int:
    return _as_int("LONGFORM_MIN_KEEP_SPAN", default, minimum=1)


def longform_min_minutes(default: float = 12.0) -> float:
    return _as_float("LONGFORM_MIN_MINUTES", default, minimum=0.0)


def longform_min_density(default: float = 1.0) -> float:
    return _as_float("LONGFORM_MIN_DENSITY", default, minimum=0.0)


def longform_episode_min_seconds(default: int = 900) -> int:
    return _as_int("LONGFORM_EPISODE_MIN_SECONDS", default, minimum=60)


def longform_episode_max_seconds(default: int = 1800) -> int:
    return _as_int("LONGFORM_EPISODE_MAX_SECONDS", default, minimum=120)


def max_shorts_queue_size(default: int = 30) -> int:
    return _as_int("MAX_SHORTS_QUEUE_SIZE", default, minimum=1)


def longform_hold_grace_days(default: int = 0) -> int:
    return _as_int("LONGFORM_HOLD_GRACE_DAYS", default, minimum=0)


load_env()


def auto_cleanup_uploaded_exports():
    return _as_bool("AUTO_CLEANUP_UPLOADED_EXPORTS", True)


def auto_cleanup_allow_scheduled():
    return _as_bool("AUTO_CLEANUP_ALLOW_SCHEDULED", True)


def auto_cleanup_min_age_minutes():
    return _as_int("AUTO_CLEANUP_MIN_AGE_MINUTES", 15)


def auto_cleanup_cache_max_age_days():
    return _as_int("AUTO_CLEANUP_CACHE_MAX_AGE_DAYS", 7, minimum=1)
