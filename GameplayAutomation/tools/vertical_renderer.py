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


def render(cuts, destination, mode, hook, captions=(), *, bed=None, encoder="h264_nvenc",
           sfx_events=(), transition_events=(), editorial=None, words=(), callouts=(),
           audio_envelope=None, frame_diffs=None, sounds_dir=None, transitions_dir=None,
           history_path=None, use_sfx_fallback=True):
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
        inputs += ["-threads","2","-ss",str(start+c.get("picture_offset",0)),"-t",str(length+.18),"-i",str(Path(c["path"]).resolve())]
        if c.get("picture_offset"):
            inputs += ["-threads","1","-ss",str(start),"-t",str(length+.18),"-i",str(Path(c["path"]).resolve())]
        sound_input = inputs.count("-i")-1
        v = (f"[{video_input}:v]fps=60:start_time=0,trim=end_frame={frames},setpts=N/(60*TB),"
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
            if c.get("stack"):
                if not 2 <= length <= 4:
                    raise ValueError("Both POVs allowed only for 2-4 seconds")
                filters += [v+f"split[l{i}][r{i}]",
                            f"[l{i}]crop=936:624:12:228[top{i}]",
                            f"[r{i}]crop=936:624:972:228[btm{i}]"]
                v = f"[top{i}][btm{i}]vstack,scale=1080:1440,"
            else:
                w = int(c["width"])//6*6
                h = w*4//3
                x = max(0,min(1920-w,round(c["x"]-w/2)))
                y = max(0,min(1080-h,round(c.get("y",540)-h/2)))
                v += f"crop={w}:{h}:{x}:{y},scale=1080:1440,"
            v += "eq=gamma=1.12,pad=1080:1920:0:240:color=0x0D1422"
        filters.append(v+f",setsar=1[v{i}]")
        sound = f"[{sound_input}:a:0]aresample=48000" if c.get("audio",True) else "anullsrc=r=48000:cl=stereo"
        if mode == COOP:
            sources = c.get("mix",[(0,.74),(1,4.3)])
            labels = ""
            for j,(stream,gain) in enumerate(sources):
                filters.append(f"[{sound_input}:a:{int(stream)}]aresample=48000,volume={float(gain)}[s{i}_{j}]")
                labels += f"[s{i}_{j}]"
            sound = labels+f"amix=inputs={len(sources)}:normalize=0:duration=longest"
        for lo,hi in c.get("mutes",[]):
            if lo < end and hi > start:
                sound += f",volume=0:enable='between(t,{lo-start-.08},{hi-start+.08})'"
        filters.append(sound+f",aformat=channel_layouts=stereo,apad,atrim=end_sample={frames*800},"
                       f"asetpts=N/SR/TB,afade=in:d=0.008,afade=out:st={max(0,length-.01)}:d=0.01[a{i}]")
        pads.append(f"[v{i}][a{i}]")
    seconds = total/60
    if not mode.minimum <= seconds <= mode.cap:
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
    prepared_sfx = audio_mix.prepare_sfx_events(
        eff_sfx,
        mode=mode,
        seconds=seconds,
        audio_envelope=audio_envelope,
        frame_diffs=frame_diffs,
        words=eff_words,
        callouts=eff_callouts,
        cut_times=cut_times,
        use_fallback=use_sfx_fallback,
    )
    sfx_inputs = []
    for item in audio_mix.resolve_sfx(prepared_sfx, seconds, sounds_dir=sounds_dir, history_path=history_path):
        sfx_inputs.append((inputs.count("-i"), item))
        inputs += ["-i", str(Path(item["path"]).resolve())]
    audio_mix.finish(filters, mode, bed_idx, seconds, bed, sfx_inputs=sfx_inputs)
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix=".render-") as tmp:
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
        duration = validate(probe(dst),mode)
        if abs(duration-seconds)>.06:
            raise ValueError("Render length mismatch")
        subprocess.run(["ffmpeg","-v","error","-xerror","-threads","3","-i",str(dst),
                        "-f","null","-"],check=True,timeout=180)
        dst.rename(destination)
    return duration
