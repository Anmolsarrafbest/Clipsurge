"""Find two-speaker exchanges and stage editable co-op stories for review."""
from pathlib import Path
import json
import re

if __package__:
    from . import voice_analysis
else:
    import voice_analysis


def group_speaker_turns(words, max_gap=0.45):
    """Collapse word tuples `(start, end, speaker, token)` into compact speaker turns."""
    turns = []
    for raw in sorted(words):
        start, end, speaker, token = float(raw[0]), float(raw[1]), str(raw[2]), str(raw[3]).strip()
        if not token:
            continue
        if turns and turns[-1]["speaker"] == speaker and start - turns[-1]["end"] <= max_gap:
            turns[-1]["end"] = max(turns[-1]["end"], end)
            turns[-1]["text"] = f"{turns[-1]['text']} {token}".strip()
        else:
            turns.append({"start": round(start, 3), "end": round(end, 3), "speaker": speaker, "text": token})
    return turns


def exchanges(words):
    """Score reactions and turns, never loudness. Keep the payoff at the end."""
    words = sorted(words)
    ranked = []
    for i, (a, b, speaker, token) in enumerate(words):
        if i + 1 < len(words) and words[i + 1][0] < b + 0.45:
            continue
        block = []
        for j in range(i, -1, -1):
            if b - words[j][0] > 26 or (block and block[-1][0] - words[j][1] > 3.5):
                break
            block.append(words[j])
        block.reverse()
        if not block or b - block[0][0] < 17:
            continue
        switches = sum(x[2] != y[2] for x, y in zip(block, block[1:]))
        if switches < 2:
            continue
        text = " ".join(w[3] for w in block)
        jokes = re.findall(r"[?!]|भाई|अरे|यार|क्या|कैसे|क्यों|कौन|bhai|kya|kaise|yaar", text, re.I)
        score = min(10, switches) * 3 + min(len(jokes), 8) * 2 + int("!" in token) * 3
        ranked.append(dict(start=max(0, block[0][0] - 1), end=b + 0.75, score=score, words=block))
    picks = []
    for story in sorted(ranked, key=lambda x: -x["score"]):
        if all(story["start"] >= p["end"] or story["end"] <= p["start"] for p in picks):
            picks.append(story)
    return picks


def detect_shadowplay_tracks(source):
    """Detect standard 2-track NVIDIA ShadowPlay recordings (0=game+friend, 1=isolated live user mic)."""
    src = Path(source)
    if not src.is_file():
        return None, None
    try:
        if __package__:
            from . import audio_intake
        else:
            import audio_intake
        report = audio_intake.inspect_recording_audio(src, sample_count=4, sample_sec=10.0)
    except Exception:
        return None, None
    streams = report.get("streams") or []
    if len(streams) == 2 and streams[1].get("classification") != "silent":
        return {"me": 1}, streams[1]
    return None, None


def candidate_limits(total_dur, *, max_override=None, target_override=None):
    """Return (max_llm_candidates, target_approved) scaled by recording duration."""
    from clipsurge import env_config
    minutes = max(0.0, float(total_dur)) / 60.0
    if minutes < 15.0:
        max_cands = 3
    elif minutes <= 60.0:
        max_cands = 8
    else:
        max_cands = 10
    cap = env_config.max_llm_candidates_per_video(10) if max_override is None else int(max_override)
    if cap > 0:
        max_cands = max(1, min(max_cands, cap))
    target = 2 if minutes <= 75.0 else 3
    t_env = env_config.target_shorts_per_video(0) if target_override is None else int(target_override)
    if t_env > 0:
        target = t_env
    return max_cands, max(1, target)


def _evaluate_unit(src, game, pick, baseline_sat, review_dir, deadline):
    if __package__:
        from . import clipsurge_edit, head_shorts_editor
    else:
        import clipsurge_edit, head_shorts_editor
    from clipsurge import env_config
    clip_id = f"{src.stem}-{int(pick['peak_sec'])}"
    ws, we = float(pick["start"]), float(pick["end"])
    w_dur = max(1.0, we - ws)
    words, _ = clipsurge_edit.transcribe_words_source_time(
        src, stream_index=1, start_s=ws, duration_s=w_dur,
    )
    frames = clipsurge_edit.sample_frames(src, ws, we, fps=2.0)
    runs = clipsurge_edit.dead_runs(frames, ws, fps=2.0, baseline_sat=baseline_sat)
    game_rms = clipsurge_edit.sample_audio_rms(src, 0, ws, we)
    mic_rms = clipsurge_edit.sample_audio_rms(src, 1, ws, we)
    units = clipsurge_edit.build_units(ws, we, words, game_rms, mic_rms, runs)
    mic_mp3 = None
    tmp_mp3_dir = None
    if env_config.attach_mic_audio_to_llm(True):
        import tempfile
        clipsurge_edit.TMP_DIR.mkdir(parents=True, exist_ok=True)
        tmp_mp3_dir = tempfile.TemporaryDirectory(dir=clipsurge_edit.TMP_DIR, prefix="cs-mp3-")
        mic_mp3 = clipsurge_edit.extract_mic_mp3(
            src, Path(tmp_mp3_dir.name) / "mic.mp3",
            stream_index=1, start_s=ws, duration_s=w_dur,
        )
    try:
        ev = head_shorts_editor.evaluate_unit_candidate(
            mode="coop_hindi",
            game=game,
            units=units,
            words=words,
            mic_rms=mic_rms,
            game_rms=game_rms,
            runs=runs,
            video_path=src,
            mic_audio_path=mic_mp3,
            clip_id=clip_id,
            review_dir=review_dir, deadline=deadline,
        )
    finally:
        if tmp_mp3_dir is not None:
            tmp_mp3_dir.cleanup()
    return ev


def stage_shadowplay_candidates(source, game, directory, *, intake_stream=None, use_llm=False,
                                review_dir=None, max_picks=None, target_approved=None,
                                min_spacing_sec=150.0, pool_size=30, use_unit_id=None, deadline=None):
    """Stage 2-track ShadowPlay co-op candidates using Action+Reaction ranking and Unit-ID single-pass editorial."""
    if __package__:
        from . import audio_intake, clipsurge_edit, head_shorts_editor, shadowplay_coop_reels as scr
    else:
        import audio_intake, clipsurge_edit, head_shorts_editor, shadowplay_coop_reels as scr
    from clipsurge import env_config, llm as clipsurge_llm

    src = Path(source)
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    dest = directory / "candidates.json"
    if use_unit_id is None:
        unit_mode = src.is_file() and src.stat().st_size > 100_000
    else:
        unit_mode = bool(use_unit_id)
    if unit_mode:
        if __package__:
            from . import candidate_state
        else:
            import candidate_state
        return candidate_state.run(src, game, directory, intake=intake_stream,
            use_llm=use_llm, evaluate=_evaluate_unit, review_dir=review_dir,
            max_picks=max_picks, target=target_approved, deadline=deadline)
    asr = audio_intake.prepare_asr_wav(src, 1, intake_stream=intake_stream)
    if asr.get("status") != "ok" or not asr.get("path"):
        data = dict(game=game, source=str(src), reviewed=False, hold="Stream 1 mic is silent or unavailable.")
    else:
        wav_path = Path(asr["path"])
        try:
            import clipsurge.config  # registers nvidia CUDA DLLs
            from faster_whisper import WhisperModel
            model = WhisperModel(
                "small", device="cuda", compute_type="float16",
                download_root=str(Path(__file__).resolve().parents[2] / "models" / "whisper"),
            )
            mic_segs = scr._transcribe_wav(model, wav_path)
            del model
        finally:
            wav_path.unlink(missing_ok=True)
        total_dur = scr._video_duration(src)
        max_llm, target_ok = candidate_limits(
            total_dur, max_override=max_picks, target_override=target_approved,
        )
        picks = scr.score_action_reaction_windows(
            src, mic_segs, total_dur, pool_size=max(pool_size, max_llm),
            win_len=24.0, min_spacing_sec=min_spacing_sec, motion_top_n=15)
        eval_pool = picks[:max_llm]
        evaluated = 0
        approved = 0
        outage_fallbacks = 0
        stopped_early = False
        quota_exhausted = False
        rate_limited = False
        for idx, pick in enumerate(picks):
            pick["rank_index"] = idx
        if use_llm and eval_pool:
            from datetime import datetime, timezone
            for idx, pick in enumerate(eval_pool):
                if clipsurge_llm.all_models_exhausted("vision"):
                    quota_exhausted = True
                    print("[coop_candidates] All LLM models exhausted for today; stopping evaluation cleanly.", flush=True)
                    break
                clip_id = f"{src.stem}-{int(pick['start'])}-{idx}"
                ev = head_shorts_editor.evaluate_candidate(
                    mode="coop_hindi",
                    game=game,
                    transcript_segments=pick["mic_segments"],
                    source_duration=total_dur,
                    video_path=src,
                    window_start=pick["start"],
                    window_end=pick["end"],
                    clip_id=clip_id,
                    review_dir=review_dir,
                )
                evaluated += 1
                pick["turns"] = pick.get("mic_segments") or []
                status = ev.get("status")
                err_kind = ev.get("error_kind")
                if status == "ok":
                    pick["editorial"] = ev["result"]
                    if ev.get("decision") == "APPROVE" or ev.get("result", {}).get("decision") == "APPROVE":
                        approved += 1
                        if approved >= target_ok:
                            stopped_early = True
                            print(f"[coop_candidates] Early-stop after {approved} approved Short(s) ({evaluated}/{min(len(picks), max_llm)} evaluated).", flush=True)
                            break
                elif status == "rate_limited" or err_kind == "rate_limited":
                    rate_limited = True
                    if clipsurge_llm.all_models_exhausted("vision"):
                        quota_exhausted = True
                    pick["editorial"] = {
                        "status": "rate_limited",
                        "error_kind": "rate_limited",
                        "fallback_used": False,
                        "reason": ev.get("reason") or "Rate-limited or quota exhausted",
                        **({"bundle_dir": ev["bundle_dir"]} if ev.get("bundle_dir") else {}),
                    }
                    print("[coop_candidates] Rate-limit/quota hit; stopping candidate loop immediately (0 fallback renders).", flush=True)
                    break
                elif status == "fallback_classic" and err_kind == "outage_5xx":
                    # Only allow true 502/503/504 outage fallback on top-ranked candidates,
                    # strictly capped at target_ok total Shorts.
                    if approved + outage_fallbacks >= target_ok:
                        break
                    outage_fallbacks += 1
                    pick["editorial"] = {
                        "status": "fallback_classic",
                        "error_kind": "outage_5xx",
                        "fallback_used": True,
                        "fallback_reason": ev.get("fallback_reason"),
                        "attempts": ev.get("attempts", []),
                        **({"bundle_dir": ev["bundle_dir"]} if ev.get("bundle_dir") else {}),
                    }
                    if approved + outage_fallbacks >= target_ok:
                        stopped_early = True
                        print(f"[coop_candidates] Outage fallback cap reached ({outage_fallbacks}/{target_ok}); stopping loop.", flush=True)
                        break
                else:
                    pick["editorial"] = {
                        "status": status,
                        "error_kind": err_kind,
                        "fallback_used": False,
                        "reason": ev.get("reason"),
                        **({"bundle_dir": ev["bundle_dir"]} if ev.get("bundle_dir") else {}),
                    }
        data = dict(
            game=game,
            source=str(src),
            reviewed=False,
            shadowplay_2track=True,
            isolated={"me": 1},
            source_duration=total_dur,
            candidates=picks,
            evaluation_summary={
                "pool_size": len(picks),
                "max_llm_candidates": max_llm,
                "target_approved": target_ok,
                "evaluated": evaluated,
                "approved": approved,
                "outage_fallbacks": outage_fallbacks,
                "stopped_early": stopped_early,
                "rate_limited": rate_limited,
                "quota_exhausted": quota_exhausted,
            },
        )
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    tmp.replace(dest)
    return data


def stage(source, game, tracks, directory, *, use_llm=False, review_dir=None, deadline=None):
    """The editor supplies Roman captions, mutes and active-player framing before approval."""
    directory.mkdir(exist_ok=True, parents=True)
    dest = directory / "candidates.json"
    if dest.exists() and (tracks or json.loads(dest.read_text("utf8")).get("version") != 2):
        return
    data = dict(game=game, source=str(source), reviewed=False)
    if not tracks:
        sp_tracks, sp_stream = detect_shadowplay_tracks(source)
        if sp_tracks:
            return stage_shadowplay_candidates(
                source, game, directory, intake_stream=sp_stream, use_llm=use_llm, review_dir=review_dir, deadline=deadline
            )
        data["hold"] = "Identify isolated mic and friend streams or supply reviewed dialogue."
    else:
        if 0 in tracks.values():
            raise ValueError("The default gameplay stream must not be analyzed as a mic")
        words = voice_analysis.transcribe(source, tracks)
        picks = exchanges(words)
        if use_llm and picks:
            if __package__:
                from . import head_shorts_editor
            else:
                import head_shorts_editor
            for idx, pick in enumerate(picks):
                turns = group_speaker_turns(pick["words"])
                clip_id = f"{Path(source).stem}-{int(pick['start'])}-{idx}"
                ev = head_shorts_editor.evaluate_candidate(
                    mode="coop_hindi",
                    game=game,
                    transcript_segments=turns,
                    video_path=Path(source) if Path(source).is_file() else None,
                    window_start=pick["start"],
                    window_end=pick["end"],
                    clip_id=clip_id,
                    review_dir=review_dir,
                )
                pick["turns"] = turns
                if ev.get("status") == "ok":
                    pick["editorial"] = ev["result"]
                elif ev.get("status") == "fallback_classic":
                    pick["editorial"] = {
                        "status": "fallback_classic",
                        "fallback_used": True,
                        "fallback_reason": ev.get("fallback_reason"),
                        "attempts": ev.get("attempts", []),
                        **({"bundle_dir": ev["bundle_dir"]} if ev.get("bundle_dir") else {}),
                    }
                else:
                    pick["editorial"] = {
                        "status": ev.get("status"),
                        "reason": ev.get("reason"),
                        **({"bundle_dir": ev["bundle_dir"]} if ev.get("bundle_dir") else {}),
                    }
        data.update(isolated=tracks, candidates=picks)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    tmp.replace(dest)
