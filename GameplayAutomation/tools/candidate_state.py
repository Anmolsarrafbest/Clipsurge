"""Persistent co-op decisions. The recording identity and peak survive rank changes."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from uuid import uuid4

from clipsurge import env_config

if __package__:
    from . import audio_intake, clipsurge_edit, shadowplay_coop_reels
else:
    import audio_intake, clipsurge_edit, shadowplay_coop_reels


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def source_key(source):
    path = Path(source)
    stat = path.stat()
    return hashlib.sha256(f"{path.resolve().as_posix().casefold()}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:20]


def transcript(source, directory, intake, retain_wav=False):
    options = [source_key(source), 1, "aligned-hi-v2", intake.get("classification"),
               intake.get("recommended_gain_db"), env_config.whisper_model(),
               env_config.whisper_compute_type(), env_config.whisper_fallback_model(),
               env_config.whisper_fallback_compute_type()]
    key = hashlib.sha256(json.dumps(options).encode()).hexdigest()[:20]
    cache = Path(directory) / f"mic-{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf8"))
    wav = cache.with_suffix(".wav") if retain_wav else None
    result = audio_intake.prepare_asr_wav(source, 1, out_wav=wav, intake_stream=intake)
    if result["status"] != "ok":
        raise ValueError("Mic unavailable for transcription")
    wav = Path(result["path"])
    model = None
    try:
        for attempt in range(2):
            try:
                if attempt:
                    model, name = clipsurge_edit.load_whisper_model(
                        env_config.whisper_fallback_model(), env_config.whisper_fallback_compute_type())
                else:
                    model, name = clipsurge_edit.load_whisper_model()
                print(f"[ASR] {name} {key}", flush=True)
                segments = shadowplay_coop_reels._transcribe_wav(model, wav)
                break
            except (RuntimeError, MemoryError):
                if attempt:
                    raise
            finally:
                model = None
                clipsurge_edit._clear_cuda_cache()
        data = {"model": name, "options": options, "key": key, "segments": segments}
        save(cache, data)
        return data
    finally:
        if not retain_wav:
            wav.unlink(missing_ok=True)


def directory_for(state_dir, source):
    return Path(state_dir) / "coop-review" / source_key(source)


def counts(data, *, verify_files=False, queue=None):
    """Missing, malformed and legacy state is never proof of completed review."""
    if data.get("version") != 2 or data.get("hold") or (verify_files and (data.get("offline") or data.get("replay"))):
        return 1, 0
    rows = data.get("candidates")
    if not isinstance(rows, list) or data.get("inventory_count") != len(rows):
        return 1, 0
    pending = unrendered = 0
    seen = set()
    for c in rows:
        if not isinstance(c, dict):
            return 1, 0
        if verify_files:
            peak = c.get("peak_sec")
            if not isinstance(peak, (int, float)) or peak in seen:
                return 1, 0
            seen.add(peak)
            if c.get("decision") == "SCORED" and data.get("shadowplay_2track", True):
                return 1, 0
        if c.get("decision") == "APPROVE":
            digest = c.get("rendered_sha256")
            path = Path(c.get("rendered_path") or "")
            if not digest or not c.get("plan"):
                unrendered += 1
            elif verify_files:
                entry = (queue or {}).get(path.name, {})
                if entry.get("approved_sha256") == digest:
                    if entry.get("status") == "uploaded" and entry.get("youtube_id"):
                        continue
                    if entry.get("status") == "queued":
                        path = Path(entry.get("queued_path") or "")
                if not path.is_file() or path.resolve() != path:
                    unrendered += 1
                else:
                    with path.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                            unrendered += 1
        elif c.get("decision") not in ("REJECT", "SCREENED_OUT", "DUPLICATE", "SCORED"):
            pending += 1
    return pending, unrendered


def read_saved(directory, source):
    path = Path(directory) / "candidates.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf8"))
    if data.get("version") != 2 or data.get("source_key") != source_key(source):
        raise ValueError("Candidate state belongs to another version or source")
    return data


def checkpoint(directory, data):
    rows = data["candidates"]
    p, u = counts(data)
    data.update(pending_candidates=p, unrendered_shorts=u)
    data["evaluation_summary"] = {
        "pool_size": len(rows),
        "triaged": sum(c.get("triage_score") is not None for c in rows),
        "forwarded": [c["id"] for c in rows if c.get("decision") == "EDITOR_PENDING"],
        "evaluated": sum(c.get("decision") in ("APPROVE", "REJECT", "DUPLICATE") for c in rows),
        "approved": sum(c.get("decision") == "APPROVE" for c in rows),
        "pending": p, "unrendered": u,
    }
    save(Path(directory) / "candidates.json", data)


def excerpt(segments, peak, duration):
    if __package__:
        from .hinglish_captions import sanitize_ascii_roman
    else:
        from hinglish_captions import sanitize_ascii_roman
    a, b = max(0, peak-15), min(duration, peak+25)
    lines = [f"[{s['start']-peak:+.1f}s] {sanitize_ascii_roman(s['text'])}"
             for s in segments if s["end"] > a and s["start"] < b]
    return " ".join(lines)[-600:]


def run(source, game, directory, *, intake, use_llm, evaluate, review_dir=None,
        max_picks=None, target=None, deadline=None, replay=None, asr_dir=None, offline=False):
    """A bounded pass over the full inventory. Resume incomplete screens and edits separately."""
    import time
    from datetime import datetime, timezone
    from clipsurge import llm
    if __package__:
        from . import moment_discovery as md, head_shorts_editor as editor
    else:
        import moment_discovery as md, head_shorts_editor as editor
    src = Path(source)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if replay is not None and not offline:
        raise ValueError("Replay is offline only")
    if offline:
        use_llm = False
    key = source_key(src)
    sig = md.extract_or_load_signals(src)
    has_mic = sig.get("has_mic", True)
    duration = sig["total_duration"]
    picks = sig["candidates"]
    previous = read_saved(directory, src)
    if previous and (previous.get("replay") != bool(replay) or previous.get("offline") != offline):
        raise ValueError("Use a separate directory for offline testing")
    if previous:
        if previous.get("hold") or previous.get("shadowplay_2track") != has_mic:
            raise ValueError("Review is on hold or audio layout changed")
        picks = previous["candidates"]
        if len(picks) != previous.get("inventory_count"):
            raise ValueError("Truncated candidate inventory")
    data = dict(version=2, game=game, source=str(src), source_key=key, reviewed=False,
                source_duration=duration, shadowplay_2track=has_mic, isolated={"me": 1} if has_mic else {},
                candidates=picks, inventory_count=len(picks), replay=bool(replay), offline=offline)
    if not has_mic:
        for rank, c in enumerate(picks):
            c.update(rank_index=rank, has_mic=False, excerpt="")
            c.setdefault("decision", "PENDING")
    elif picks and not all("excerpt" in c for c in picks):
        tr = transcript(src, asr_dir or directory, intake or {}, retain_wav=offline)
        data["asr"] = dict(key=tr["key"], model=tr["model"])
        for rank, c in enumerate(picks):
            c.update(rank_index=rank, has_mic=True,
                     mic_gain_db=(intake or {}).get("recommended_gain_db", 0.))
            c.setdefault("excerpt", excerpt(tr["segments"], c["peak_sec"], duration))
            c.setdefault("decision", "PENDING")
    elif previous.get("asr"):
        data["asr"] = previous["asr"]
    checkpoint(directory, data)
    if not (use_llm or offline):
        return data
    limit = env_config.max_discovered_candidates() if max_picks is None else max_picks
    threshold = env_config.triage_min_score()
    limit = limit if limit > 0 else len(picks)
    pool = picks[:limit] if offline else picks
    remaining = [c for c in pool if c["decision"] in ("PENDING", "RESCAN")]
    # A failed rescue keeps its slot across retries. Never create an unreachable third RESCAN.
    reserved = sum(bool(c.get("rescanned")) or c.get("decision") == "RESCAN" for c in picks)
    for c in remaining[:limit]:
        if deadline is not None and time.time() >= deadline:
            break
        pk = int(c["peak_sec"])
        if offline:
            # Exercise the actual multimodal payload builder, with a local response adapter.
            def local_response(system, parts):
                if [p["type"] for p in parts] != ["text", "image_url", "input_audio"]:
                    raise ValueError("Missing offline evidence")
                return {"results": [dict(replay[pk], id=f"{key}__{pk}")]} if replay and pk in replay else {"results": []}
        else:
            local_response = None
        kwargs = dict(game=game, video_path=src, source_duration=duration,
                      review_dir=review_dir or directory, deadline=deadline, llm_call=local_response)
        late = c["decision"] == "RESCAN"
        try:
            if not late:
                rows = editor.triage_candidates_batch([c], **kwargs)
                if not rows:
                    if c.get("triage_error"):
                        checkpoint(directory, data)
                        break
                    continue
                result = rows[0]
                if (not offline and reserved < 2 and 4 <= result["score"] <= 6 and not result["payoff_present"]
                        and c["local_score"] >= 1.5):
                    reserved += 1
                    c.update(decision="RESCAN", initial_screen=result)
                    checkpoint(directory, data)
                    late = True
            if late:
                rows = editor.triage_candidates_batch([c], late=True, **kwargs)
                if not rows:
                    if c.get("triage_error"):
                        break
                    continue
                result = rows[0]
                c["rescanned"] = True
            passed = md.winners([result], {c["id"]: c}, min_score=threshold)
            c["decision"] = ("EDITOR_PENDING" if has_mic else "SCORED") if passed else "SCREENED_OUT"
            if late and not passed and result["score"] >= 4:
                c["decision"] = "REVIEW"
            c.pop("triage_error", None)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            c["triage_error"] = type(exc).__name__
        finally:
            checkpoint(directory, data)
    if offline or not has_mic:
        return data
    winners = sorted((c for c in picks if c["decision"] == "EDITOR_PENDING"),
                     key=lambda c: (-c["triage_score"], -c["local_score"], c["peak_sec"]))
    approved = [c["plan"]["segments"] for c in picks if c.get("plan")]
    baseline = None
    initial_count = len(approved)
    for c in winners[:env_config.max_llm_candidates_per_video(8) or None]:
        if (target and len(approved) - initial_count >= target) or llm.all_models_exhausted("vision"):
            break
        if deadline is not None and time.time() >= deadline:
            break
        if baseline is None:
            baseline = clipsurge_edit.compute_baseline_sat(src, duration)
        ev = evaluate(src, game, c, baseline, review_dir, deadline)
        c["editor_status"] = ev.get("status")
        c["editor_attempts"] = ev.get("attempts", [])
        if ev.get("reason"):
            c["editor_reason"] = ev["reason"]
        c["editor_model"] = ev.get("model_used")
        plan = ev.get("plan") or {}
        if ev.get("status") != "ok" or plan.get("decision") not in ("APPROVE", "REJECT"):
            checkpoint(directory, data)
            break
        if plan["decision"] == "REJECT":
            c.update(decision="REJECT", editorial=plan)
        elif md.is_duplicate_overlap(plan["segments"], approved):
            c["decision"] = "DUPLICATE"
        else:
            approved.append(plan["segments"])
            c.update(plan=plan, decision="APPROVE", source_video=str(src),
                     created_at=datetime.now(timezone.utc).isoformat(),
                     editorial=dict(decision="APPROVE", top_hook_text=plan["hook"],
                         youtube_title=plan["youtube_title"], youtube_description=plan["youtube_description"],
                         sfx_events=plan["sfx_events"], triage_score=c["triage_score"],
                         segments=[dict(start_sec=a, end_sec=b) for a,b in plan["segments"]]))
        checkpoint(directory, data)
    return data

