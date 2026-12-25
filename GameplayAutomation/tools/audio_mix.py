"""FFmpeg foreground mix, optional modular BGM bed, micro-snapped SFX, and capped mixer timed to the final EDL."""
from pathlib import Path

if __package__:
    from . import asset_library
else:
    import asset_library

STATE = Path(__file__).resolve().parents[1] / "state"
SFX_LEVEL_DB = -13
SFX_MAX_PER_SHORT = 2
SFX_MIN_GAP_SEC = 3.0
SNAP_WINDOW_SEC = 1.2
TRANSITION_LEAD_SEC = 0.08


def music(mode, *, seed="", sounds_dir=None, history_path=None, record_history=True):
    return asset_library.pick_bgm(
        mode,
        seed=seed,
        sounds_dir=sounds_dir,
        fallback_state_dir=STATE,
        history_path=history_path,
        record_history=record_history,
    )


def _peak_in_window(samples, target_t, window):
    """Return timestamp `t` with strongest local jump/value inside `[target_t - window, target_t + window]`."""
    lo, hi = target_t - window, target_t + window
    in_win = [(float(t), float(v)) for t, v in (samples or ()) if lo <= float(t) <= hi]
    if not in_win:
        return None
    return max(in_win, key=lambda pair: pair[1])[0]


def _word_boundaries(words):
    bounds = []
    for item in words or ():
        if isinstance(item, dict):
            s = item.get("start", item.get("s"))
            e = item.get("end", item.get("e"))
            if s is not None:
                bounds.append(float(s))
            if e is not None:
                bounds.append(float(e))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            bounds.append(float(item[0]))
            bounds.append(float(item[1]))
    return bounds


def snap_sfx_timestamp(
    event: dict,
    *,
    edited_duration: float,
    audio_envelope=None,
    frame_diffs=None,
    words=(),
    callouts=(),
    cut_times=(),
    window: float = SNAP_WINDOW_SEC,
) -> float:
    """Deterministically refine an LLM SFX timestamp within ±1.2s (0 LLM tokens)."""
    target = float(event.get("relative_sec", 0.0))
    cat = str(event.get("category") or "").strip().lower()
    dur = max(0.0, float(edited_duration))
    snapped = target

    if cat == "ui":
        starts = [float(c["relative_start_sec"]) for c in (callouts or ()) if isinstance(c, dict) and "relative_start_sec" in c]
        if starts:
            in_win = [s for s in starts if abs(s - target) <= window]
            snapped = min(in_win or starts, key=lambda s: abs(s - target))
    elif cat == "transitions":
        cuts = [float(t) for t in (cut_times or ())]
        if cuts:
            nearest_cut = min(cuts, key=lambda t: abs(t - target))
            snapped = nearest_cut - TRANSITION_LEAD_SEC
    elif cat == "impact":
        hit = _peak_in_window(audio_envelope, target, window)
        if hit is None:
            hit = _peak_in_window(frame_diffs, target, window)
        if hit is not None:
            snapped = hit
    elif cat == "comedy":
        bounds = [b for b in _word_boundaries(words) if abs(b - target) <= window]
        if bounds:
            snapped = min(bounds, key=lambda b: abs(b - target))
        else:
            hit = _peak_in_window(audio_envelope, target, window)
            if hit is not None:
                snapped = hit

    return round(min(dur, max(0.0, snapped)), 3)


def default_fallback_sfx(mode, *, callouts=(), cut_times=(), edited_duration: float = 0.0) -> list[dict]:
    """Deterministic fallback when LLM is off/rate-limited or returns no sfx_events (max 1 cue)."""
    mode_name = mode.name if hasattr(mode, "name") else str(mode)
    if mode_name == "solo_silent" and callouts:
        first = callouts[0]
        if isinstance(first, dict) and "relative_start_sec" in first:
            t = max(0.0, min(float(edited_duration), float(first["relative_start_sec"])))
            return [{"relative_sec": round(t, 3), "category": "ui", "cue": "pop"}]
    if cut_times:
        cut_t = float(cut_times[0])
        t = max(0.0, min(float(edited_duration), cut_t - TRANSITION_LEAD_SEC))
        return [{"relative_sec": round(t, 3), "category": "transitions", "cue": "whoosh"}]
    return []


def prepare_sfx_events(
    sfx_events,
    *,
    mode,
    seconds: float,
    audio_envelope=None,
    frame_diffs=None,
    words=(),
    callouts=(),
    cut_times=(),
    use_fallback: bool = True,
) -> list[dict]:
    """Snap candidate SFX events, fall back deterministically if empty, and enforce max 2 + >=3.0s gap."""
    raw = list(sfx_events or ())
    if not raw and use_fallback:
        raw = default_fallback_sfx(mode, callouts=callouts, cut_times=cut_times, edited_duration=seconds)
    snapped_list = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        t = snap_sfx_timestamp(
            item,
            edited_duration=seconds,
            audio_envelope=audio_envelope,
            frame_diffs=frame_diffs,
            words=words,
            callouts=callouts,
            cut_times=cut_times,
        )
        snapped_list.append({
            "relative_sec": t,
            "category": str(item.get("category") or "").strip().lower(),
            "cue": str(item.get("cue") or "").strip().lower(),
        })
    final = []
    for item in sorted(snapped_list, key=lambda x: x["relative_sec"]):
        if len(final) >= SFX_MAX_PER_SHORT:
            break
        if not (0.0 <= item["relative_sec"] <= float(seconds)):
            continue
        if final and item["relative_sec"] - final[-1]["relative_sec"] < SFX_MIN_GAP_SEC:
            continue
        final.append(item)
    return final


def resolve_sfx(sfx_events, seconds, *, sounds_dir=None, history_path=None, record_history=True):
    """Enforce max 2 SFX per Short, duration bounds, and >=3.0s spacing; skip empty folders."""
    chosen = []
    for item in sorted(sfx_events or (), key=lambda x: float(x.get("relative_sec", 0.0))):
        if len(chosen) >= SFX_MAX_PER_SHORT:
            break
        t = float(item.get("relative_sec", -1.0))
        if not (0.0 <= t <= float(seconds)):
            continue
        if chosen and t - chosen[-1]["relative_sec"] < SFX_MIN_GAP_SEC:
            continue
        cat = str(item.get("category") or "").strip().lower()
        cue = str(item.get("cue") or "").strip().lower()
        path = asset_library.pick_sfx(
            cat,
            cue,
            seed=f"{cat}:{cue}:{t:.2f}",
            sounds_dir=sounds_dir,
            history_path=history_path,
            record_history=record_history,
        )
        if path is None:
            continue
        chosen.append({"relative_sec": round(t, 3), "category": cat, "cue": cue, "path": path})
    return chosen


def finish(filters, mode, bed_idx, seconds, bed, *, sfx_inputs=()):
    filters.append("[fg]alimiter=limit=0.90:level=0:latency=1[clean]")
    mix_labels = ["[clean]"]
    if bed:
        filters.append(
            f"[{bed_idx}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
            f"atrim=duration={seconds},asetpts=N/SR/TB,loudnorm=I={mode.bed_db}:LRA=7:TP=-8,aresample=48000[bed]"
        )
        if mode.name == "coop_hindi":
            filters += [
                "[clean]asplit[main][key]",
                "[bed][key]sidechaincompress=threshold=0.07:ratio=2:attack=12:release=220[duck]",
            ]
            mix_labels = ["[main]", "[duck]"]
        else:
            mix_labels.append("[bed]")
    for i, (in_idx, item) in enumerate(sfx_inputs):
        delay_ms = max(0, int(round(item["relative_sec"] * 1000)))
        filters.append(
            f"[{in_idx}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
            f"volume={SFX_LEVEL_DB}dB,adelay={delay_ms}|{delay_ms},asetpts=N/SR/TB[sfx{i}]"
        )
        mix_labels.append(f"[sfx{i}]")
    if len(mix_labels) == 1:
        mix = mix_labels[0]
    else:
        mix = "".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
    filters.append(
        mix + f"loudnorm=I=-14:TP=-1.0:LRA=11,aresample=48000,alimiter=limit=.94:level=0:latency=1,atrim=duration={seconds}[audio]"
    )
