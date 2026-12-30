"""Render an ordered list of source intervals with synchronized 60 fps video and audio."""
import json
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from . import asset_library, audio_mix, hinglish_captions
    from .content_modes import COOP, SOLO, PROFILE, validate
else:
    import asset_library, audio_mix, hinglish_captions
    from content_modes import COOP, SOLO, PROFILE, validate


def probe(path):
    return json.loads(subprocess.check_output(["ffprobe","-v","error","-show_format",
                                               "-show_streams","-of","json",str(path)]))


def qa_check_render(path, mode, *, max_duration_override=None):
    """Stage 2 post-render audio + video QA gate (0 LLM tokens)."""
    import re
    if max_duration_override is not None:
        data = probe(path)
        v = next(x for x in data["streams"] if x["codec_type"] == "video")
        audio = [x for x in data["streams"] if x["codec_type"] == "audio"]
        duration = float(data["format"]["duration"])
        from fractions import Fraction
        if (v["width"], v["height"]) != (1080, 1920) or Fraction(v["avg_frame_rate"]) != 60:
            raise ValueError("Expected 1080x1920 at 60 fps")
        if not 10.0 <= duration <= float(max_duration_override) + 0.1 or abs(float(v["duration"]) - duration) > 0.1:
            raise ValueError(f"Duration outside Unit-ID bounds: {duration:.3f}s")
        if len(audio) != 1 or abs(float(audio[0]["duration"]) - duration) > 0.15:
            raise ValueError("Missing or unsynchronized final mix")
    else:
        duration = validate(probe(path), mode)
    err = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    ).stderr
    m_mean = re.search(r"mean_volume:\s*([-\d.]+|-inf)\s*dB", err)
    m_max = re.search(r"max_volume:\s*([-\d.]+|-inf)\s*dB", err)
    mean_db = (-91.0 if m_mean.group(1) == "-inf" else float(m_mean.group(1))) if m_mean else None
    max_db = (-91.0 if m_max.group(1) == "-inf" else float(m_max.group(1))) if m_max else None
    warnings = []
    if max_db is not None and max_db < -45.0:
        raise ValueError(f"Rendered Short audio is silent (max {max_db:.1f} dB)")
    if max_db is not None and max_db > -0.2:
        warnings.append(f"Near-clipping peak detected ({max_db:.1f} dB)")
    return {
        "ok": True,
        "duration_sec": round(duration, 3),
        "mean_volume_db": mean_db,
        "max_volume_db": max_db,
        "warnings": warnings,
    }


def _compute_cuts_audio_envelope(cuts, *, chunk_sec: float = 0.05):
    """Lightweight 8 kHz mono RMS onset-jump envelope across cuts for impact SFX snapping."""
    import numpy as np

    sr = 8000
    chunk_samples = max(1, int(round(sr * chunk_sec)))
    envelope = []
    elapsed = 0.0
    for c in cuts:
        dur = max(0.0, float(c["end"]) - float(c["start"]))
        if dur <= 0.0 or not c.get("audio", True):
            elapsed += dur
            continue
        try:
            raw = subprocess.check_output(
                [
                    "ffmpeg", "-v", "error", "-nostdin",
                    "-ss", f"{float(c['start']):.3f}", "-t", f"{dur:.3f}",
                    "-i", str(Path(c["path"]).resolve()),
                    "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-",
                ],
                timeout=30,
            )
            pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            n_chunks = len(pcm) // chunk_samples
            if n_chunks > 0:
                rms = np.sqrt((pcm[:n_chunks * chunk_samples].reshape(n_chunks, chunk_samples) ** 2).mean(axis=1))
                # Favor sudden onset spikes (positive RMS jump + mild magnitude tie-break)
                jumps = np.diff(rms, prepend=rms[0])
                scores = np.maximum(0.0, jumps) * 2.0 + rms * 0.25
                for idx, val in enumerate(scores):
                    envelope.append((round(elapsed + idx * chunk_sec, 3), float(val)))
        except Exception:
            pass
        elapsed += dur
    return envelope


def render(cuts, destination, mode, hook, captions=(), *, bed=None, encoder="h264_nvenc",
           sfx_events=(), transition_events=(), editorial=None, words=(), callouts=(),
           audio_envelope=None, frame_diffs=None, sounds_dir=None, transitions_dir=None,
           history_path=None, use_sfx_fallback=True, pre_rebased=False, max_duration_override=None,
           retain_work=False):
    destination = Path(destination).absolute()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    if not cuts or not hook.strip():
        raise ValueError("Missing cuts or hook")
    if bed is None:
        bed = audio_mix.music(mode, seed=destination.stem, sounds_dir=sounds_dir, history_path=history_path)
    ed = editorial if isinstance(editorial, dict) else {}
    eff_sfx = sfx_events or ed.get("sfx_events") or ()
    eff_transitions = transition_events or ed.get("transition_events") or ()
    eff_callouts = callouts or ed.get("silent_callouts") or ()
    eff_words = words or captions
    filters,inputs,pads = [],[],[]
    cut_times = []
    total = 0
    for i,c in enumerate(cuts):
        start,end = c["start"],c["end"]
        frames = round((end-start)*60)
        if start<0 or frames < 1:
            raise ValueError("Invalid source bounds")
        length = frames/60
        total += frames
        if i < len(cuts) - 1:
            cut_times.append(total / 60)
        video_input = inputs.count("-i")
        inputs += ["-threads","2","-ss",f"{start+c.get('picture_offset',0):.6f}","-t",f"{length+0.5:.6f}","-i",str(Path(c["path"]).resolve())]
        if c.get("picture_offset"):
            inputs += ["-threads","1","-ss",f"{start:.6f}","-t",f"{length+0.5:.6f}","-i",str(Path(c["path"]).resolve())]
        sound_input = inputs.count("-i")-1
        v = (f"[{video_input}:v]setpts=PTS-STARTPTS,fps=60:start_time=0,tpad=stop_mode=clone:stop_duration=0.5,trim=end_frame={frames},setpts=N/(60*TB),"
             "scale=1920:1080,setsar=1,format=yuv420p,")
        if mode == SOLO:
            if c.get("kill_feed"):
                filters += [v+f"split[aim{i}][feed{i}]",
                            f"[aim{i}]crop=608:1080,scale=1080:1920[focus{i}]",
                            f"[feed{i}]crop=384:174:1536:78,scale=640:290[hud{i}]"]
                v = f"[focus{i}][hud{i}]overlay=212:248"
            else:
                v += "crop=608:1080,scale=1080:1920"
        else:
            layout = c.get("layout")
            if layout == "horizontal_split":
                filters += [
                    v + f"split[ht{i}][hb{i}]",
                    f"[ht{i}]crop=1920:532:0:0,scale=1080:956:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:956[top{i}]",
                    f"[hb{i}]crop=1920:532:0:548,scale=1080:956:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:956[btm{i}]",
                    f"color=c=0x0D1422:s=1080x8:r=60:d={length:.4f}[div{i}]",
                ]
                v = f"[top{i}][div{i}][btm{i}]vstack=inputs=3,eq=gamma=1.12"
            elif layout == "vertical_split" or c.get("stack"):
                if c.get("stack") and not layout and not 2 <= length <= 4:
                    raise ValueError("Both POVs allowed only for 2-4 seconds")
                filters += [
                    v + f"split[l{i}][r{i}]",
                    f"[l{i}]crop=960:850:0:115,scale=1080:956:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:956[top{i}]",
                    f"[r{i}]crop=960:850:960:115,scale=1080:956:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:956[btm{i}]",
                    f"color=c=0x0D1422:s=1080x8:r=60:d={length:.4f}[div{i}]",
                ]
                v = f"[top{i}][div{i}][btm{i}]vstack=inputs=3,eq=gamma=1.12"
            else:
                cx = float(c.get("x", 960))
                x = max(0, min(1920 - 608, round(cx - 304)))
                v += f"crop=608:1080:{x}:0,scale=1080:1920:flags=lanczos,unsharp=5:5:0.4:5:5:0.0,eq=gamma=1.12"
        filters.append(v+f",setsar=1[v{i}]")
        sound = f"[{sound_input}:a:0]aresample=48000:async=1:first_pts=0" if c.get("audio",True) else "anullsrc=r=48000:cl=stereo"
        if mode.name == COOP.name:
            sources = c.get("mix",[(0,.74),(1,4.3)])
            labels = ""
            for j,(stream,gain) in enumerate(sources):
                filters.append(f"[{sound_input}:a:{int(stream)}]aresample=48000:async=1:first_pts=0,volume={float(gain)}[s{i}_{j}]")
                labels += f"[s{i}_{j}]"
            sound = labels+f"amix=inputs={len(sources)}:normalize=0:duration=longest"
        for lo,hi in c.get("mutes",[]):
            if lo < end and hi > start:
                sound += f",volume=0:enable='between(t,{lo-start-.08},{hi-start+.08})'"
        filters.append(sound+f",aformat=channel_layouts=stereo,apad,atrim=end_sample={frames*800},"
                       f"asetpts=N/SR/TB,afade=in:d=0.03,afade=out:st={max(0,length-.03):.6f}:d=0.03[a{i}]")
        pads.append(f"[v{i}][a{i}]")
    seconds = total/60
    max_cap = float(max_duration_override) if max_duration_override is not None else float(mode.cap)
    min_cap = 10.0 if max_duration_override is not None else float(mode.minimum)
    if not min_cap <= seconds <= max_cap:
        raise ValueError(f"Re-cut required ({seconds:.2f}s)")
    filters.append("".join(pads)+f"concat=n={len(cuts)}:v=1:a=1[base][fg]")
    v_label = "base"
    resolved_tr = []
    for item in (eff_transitions or ())[:2]:
        b_idx = item.get("segment_boundary_index")
        if isinstance(b_idx, int) and 0 <= b_idx < len(cut_times):
            tr = asset_library.pick_transition(item.get("style", ""), seed=f"{destination.stem}:{b_idx}",
                                               transitions_dir=transitions_dir)
            if tr and tr.get("kind") in {"motion_overlay", "luma_matte"}:
                resolved_tr.append((cut_times[b_idx], tr))
    for k, (cut_t, tr) in enumerate(resolved_tr):
        dur = min(0.5, float(tr.get("duration", 0.4)))
        offset = max(0.0, cut_t - dur / 2.0)
        tr_idx = inputs.count("-i")
        inputs += ["-i", str(Path(tr["path"]).resolve())]
        next_v = f"trv{k}"
        if tr["kind"] == "motion_overlay":
            filters.append(
                f"[{tr_idx}:v]fps=60,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                f"format=yuva420p,trim=duration={dur:.3f},setpts=PTS-STARTPTS+{offset:.3f}/TB[ov{k}]"
            )
        else:
            filters.append(
                f"[{tr_idx}:v]fps=60,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                f"format=gray,trim=duration={dur:.3f},setpts=PTS-STARTPTS+{offset:.3f}/TB[lm{k}];"
                f"color=c=0x0D1422:s=1080x1920:r=60:d={dur:.3f},setpts=PTS-STARTPTS+{offset:.3f}/TB[lc{k}];"
                f"[lc{k}][lm{k}]alphamerge[ov{k}]"
            )
        filters.append(f"[{v_label}][ov{k}]overlay=0:0:eof_action=pass:shortest=0[{next_v}]")
        v_label = next_v
    filters.append(f"[{v_label}]fps=60,ass=words.ass,format=yuv420p[video]")
    bed_idx = None
    if bed:
        bed_idx = inputs.count("-i")
        inputs += ["-stream_loop","-1","-i",str(Path(bed).resolve())]
    eff_env = audio_envelope
    need_env = (
        len(eff_sfx or ()) < 2
        or any(
            isinstance(e, dict) and str(e.get("category") or e.get("sfx") or "").strip().lower() in {"impact", "boom", "vine_boom", "thud", "hit", "crash", "explosion"}
            for e in (eff_sfx or ())
        )
    )
    if eff_env is None and frame_diffs is None and need_env:
        eff_env = _compute_cuts_audio_envelope(cuts)
    prepared_sfx = audio_mix.prepare_sfx_events(
        eff_sfx,
        mode=mode,
        seconds=seconds,
        audio_envelope=eff_env,
        frame_diffs=frame_diffs,
        words=eff_words,
        callouts=eff_callouts,
        cut_times=cut_times,
        use_fallback=(False if pre_rebased else use_sfx_fallback),
    )
    sfx_inputs = []
    applied_labels = []
    for item in audio_mix.resolve_sfx(prepared_sfx, seconds, sounds_dir=sounds_dir, history_path=history_path):
        sfx_inputs.append((inputs.count("-i"), item))
        inputs += ["-i", str(Path(item["path"]).resolve())]
        applied_labels.append(f"{item['cue']}@{item['relative_sec']:.2f}s")
    print(f"[audio_mix] Applied SFX: {', '.join(applied_labels) if applied_labels else 'none'}", flush=True)
    audio_mix.finish(filters, mode, bed_idx, seconds, bed, sfx_inputs=sfx_inputs)
    from contextlib import nullcontext
    workdir = (nullcontext(tempfile.mkdtemp(dir=destination.parent, prefix=".render-"))
               if retain_work else tempfile.TemporaryDirectory(dir=destination.parent, prefix=".render-"))
    with workdir as tmp:
        work = Path(tmp)
        hinglish_captions.subtitles(work/"words.ass",hook,captions,seconds,solo=mode==SOLO)
        base = ["ffmpeg","-v","error","-xerror","-nostdin","-filter_complex_threads","4",*inputs,
                "-filter_complex",";".join(filters),"-map","[video]","-map","[audio]"]
        for codec in dict.fromkeys((encoder,"libx264")):
            dst = work/(codec+".mp4")
            quality = ["-preset","p4","-cq","19","-b:v","0"] if codec=="h264_nvenc" else [
                "-threads","4","-preset","veryfast","-crf","18"]
            proc = subprocess.run([*base,"-c:v",codec,*quality,"-c:a","aac","-b:a","192k",
                "-metadata","comment="+PROFILE+" "+mode.name,"-movflags","+faststart",str(dst)],
                cwd=work,stderr=subprocess.PIPE,timeout=900)
            if proc.returncode == 0:
                break
            if codec == "libx264" or b"nvenc" not in proc.stderr.lower():
                raise RuntimeError(proc.stderr.decode(errors="replace")[-900:])
        qa = qa_check_render(dst, mode, max_duration_override=max_duration_override)
        duration = qa["duration_sec"]
        if abs(duration-seconds)>.06:
            raise ValueError("Render length mismatch")
        subprocess.run(["ffmpeg","-v","error","-xerror","-threads","3","-i",str(dst),
                        "-f","null","-"],check=True,timeout=180)
        dst.rename(destination)
    return duration
