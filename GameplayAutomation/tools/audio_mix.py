"""FFmpeg foreground mix, optional modular BGM bed, micro-snapped SFX, and capped mixer timed to the final EDL."""
from pathlib import Path

if __package__:
    from . import asset_library
else:
    import asset_library

STATE = Path(__file__).resolve().parents[1] / "state"
SFX_LEVEL_DB = -11
SFX_MAX_PER_SHORT = 4
SFX_MIN_GAP_SEC = 1.8
SNAP_WINDOW_SEC = 1.2
TRANSITION_LEAD_SEC = 0.08

SFX_ALIASES = {
    "vine_boom": ("impact", "vine_boom"),
    "vineboom": ("impact", "vine_boom"),
    "vine": ("impact", "vine_boom"),
    "boom": ("impact", "vine_boom"),
    "bass": ("impact", "bass_thud"),
    "bass_thud": ("impact", "bass_thud"),
    "thud": ("impact", "bass_thud"),
    "hit": ("impact", "bass_thud"),
    "impact": ("impact", "bass_thud"),
    "crash": ("impact", "vine_boom"),
    "explosion": ("impact", "vine_boom"),
    "bang": ("impact", "bass_thud"),
    "gunshot": ("impact", "bass_thud"),
    "slam": ("impact", "bass_thud"),
    "dramatic_hit": ("impact", "desi_dramatic_hit"),
    "dramatic": ("impact", "desi_dramatic_hit"),
    "shock": ("impact", "desi_dramatic_hit"),
    "drama": ("impact", "desi_dramatic_hit"),
    "whoosh": ("transitions", "whoosh"),
    "simple_whoosh": ("transitions", "simple_whoosh"),
    "swoosh": ("transitions", "swoosh"),
    "fast_swoosh": ("transitions", "fast_swoosh"),
    "swish": ("transitions", "whoosh"),
    "cut": ("transitions", "whoosh"),
    "transition": ("transitions", "whoosh"),
    "glitch": ("transitions", "glitch_whoosh"),
    "glitch_whoosh": ("transitions", "glitch_whoosh"),
    "record_scratch": ("comedy", "record_scratch"),
    "scratch": ("comedy", "record_scratch"),
    "record": ("comedy", "record_scratch"),
    "fail": ("comedy", "fail_trombone"),
    "fail_trombone": ("comedy", "fail_trombone"),
    "trombone": ("comedy", "fail_trombone"),
    "sad": ("comedy", "fail_trombone"),
    "bonk": ("comedy", "cartoon_bonk"),
    "cartoon_bonk": ("comedy", "cartoon_bonk"),
    "comedy": ("comedy", "cartoon_bonk"),
    "funny": ("comedy", "cartoon_bonk"),
    "windows_error": ("comedy", "windows_error"),
    "error": ("comedy", "windows_error"),
    "tabla": ("comedy", "tabla"),
    "sitar": ("comedy", "sitar"),
    "dhol": ("comedy", "dhol"),
    "pop": ("ui", "bubble_pop"),
    "bubble_pop": ("ui", "bubble_pop"),
    "bubble": ("ui", "bubble_pop"),
    "click": ("ui", "crisp_click"),
    "crisp_click": ("ui", "crisp_click"),
    "tick": ("ui", "crisp_click"),
    "bell": ("ui", "desi_bell_ding"),
    "ding": ("ui", "desi_bell_ding"),
}


def normalize_sfx_event(item) -> dict | None:
    """Normalize both {"relative_sec","category","cue"} and {"time","sfx","reason"} schemas."""
    if not isinstance(item, dict):
        return None
    raw_t = item.get("relative_sec") if item.get("relative_sec") is not None else item.get("time")
    if raw_t is None:
        return None
    try:
        rel_t = float(raw_t)
    except (TypeError, ValueError):
        return None
    raw_cue = str(item.get("cue") or item.get("sfx") or "").strip().lower().replace("-", "_").replace(" ", "_")
    raw_cat = str(item.get("category") or "").strip().lower()
    if raw_cue in SFX_ALIASES:
        mapped_cat, mapped_cue = SFX_ALIASES[raw_cue]
        cat = raw_cat if raw_cat in {"impact", "comedy", "ui", "transitions"} else mapped_cat
        cue = mapped_cue
    elif raw_cat in {"impact", "comedy", "ui", "transitions"}:
        cat, cue = raw_cat, (raw_cue or "thud")
    else:
        return None
    return {"relative_sec": round(max(0.0, rel_t), 3), "category": cat, "cue": cue}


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


def default_fallback_sfx(mode, *, callouts=(), cut_times=(), edited_duration: float = 0.0, audio_envelope=None) -> list[dict]:
    """Deterministic SFX floor ensuring hook + cut + peak impact always land when LLM SFX is missing."""
    mode_name = mode.name if hasattr(mode, "name") else str(mode)
    dur = max(0.0, float(edited_duration))
    events = []
    # 1. Opening hook cue at t=0.05s
    if mode_name == "solo_silent" and callouts:
        first = callouts[0]
        if isinstance(first, dict) and "relative_start_sec" in first:
            t = max(0.0, min(dur, float(first["relative_start_sec"])))
            events.append({"relative_sec": round(t, 3), "category": "ui", "cue": "bubble_pop"})
    if not events:
        events.append({"relative_sec": 0.05 if dur >= 0.2 else 0.0, "category": "transitions", "cue": "whoosh"})
    # 2. Internal cut transition whoosh
    for cut_t in (cut_times or ())[:1]:
        t = max(0.0, min(dur, float(cut_t) - TRANSITION_LEAD_SEC))
        if all(abs(t - e["relative_sec"]) >= SFX_MIN_GAP_SEC for e in events):
            events.append({"relative_sec": round(t, 3), "category": "transitions", "cue": "whoosh"})
    # 3. Peak Stream-0 impact thud/vine_boom (avoiding opening 1.5s)
    if dur >= 4.0:
        late = [(float(t), float(v)) for t, v in (audio_envelope or ()) if 1.5 <= float(t) <= max(1.5, dur - 0.3)]
        peak_t = max(late, key=lambda pair: pair[1])[0] if late else min(dur - 1.0, dur * 0.65)
        if all(abs(peak_t - e["relative_sec"]) >= SFX_MIN_GAP_SEC for e in events):
            events.append({"relative_sec": round(peak_t, 3), "category": "impact", "cue": "vine_boom"})
    return events[:SFX_MAX_PER_SHORT]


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
    """Normalize aliases, snap timestamps, enforce deterministic floor (>=2 SFX), and cap at SFX_MAX_PER_SHORT."""
    raw = []
    for item in (sfx_events or ()):
        norm = normalize_sfx_event(item)
        if norm is not None:
            raw.append(norm)
    snapped_list = []
    for item in raw:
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
            "category": item["category"],
            "cue": item["cue"],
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
    # Deterministic floor: inject missing hook/cut/impact cues if fewer than 2 valid events survived.
    if use_fallback and len(final) < 2:
        floor = default_fallback_sfx(
            mode, callouts=callouts, cut_times=cut_times, edited_duration=seconds, audio_envelope=audio_envelope,
        )
        for fb in floor:
            if len(final) >= SFX_MAX_PER_SHORT:
                break
            if all(abs(fb["relative_sec"] - existing["relative_sec"]) >= SFX_MIN_GAP_SEC for existing in final):
                final.append(fb)
        final.sort(key=lambda x: x["relative_sec"])
    return final


def resolve_sfx(sfx_events, seconds, *, sounds_dir=None, history_path=None, record_history=True):
    """Enforce max SFX per Short, duration bounds, and spacing; fall back to any matching category file."""
    chosen = []
    for item in sorted(sfx_events or (), key=lambda x: float(x.get("relative_sec", 0.0))):
        if len(chosen) >= SFX_MAX_PER_SHORT:
            break
        norm = normalize_sfx_event(item) or item
        t = float(norm.get("relative_sec", -1.0))
        if not (0.0 <= t <= float(seconds)):
            continue
        if chosen and t - chosen[-1]["relative_sec"] < SFX_MIN_GAP_SEC:
            continue
        cat = str(norm.get("category") or "").strip().lower()
        cue = str(norm.get("cue") or "").strip().lower()
        path = asset_library.pick_sfx(
            cat,
            cue,
            seed=f"{cat}:{cue}:{t:.2f}",
            sounds_dir=sounds_dir,
            history_path=history_path,
            record_history=record_history,
        )
        if path is None:
            print(f"[audio_mix] WARNING: missing SFX asset for {cat}/{cue}@{t:.2f}s", flush=True)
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
