"""Add one cold open to a finished, censored co-op Short before publication."""
import json
from pathlib import Path
import subprocess
import tempfile

EFFECT = Path(__file__).resolve().parents[1] / 'state' / 'rainbow-beep.mkv'
MARK = "coop-rainbow-v1"


def info(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]))


def reaction_start(path, seconds):
    """Fallback for edits with no editorial cue. Prefer animated exchanges with quiet edges."""
    import numpy as np
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path),
                                   "-vn", "-af", "highpass=f=200,lowpass=f=3600",
                                   "-ac", "1", "-ar", "8000", "-f", "f32le", "-"])
    a = np.frombuffer(raw, dtype="<f4")
    env = np.sqrt(np.mean(a[:len(a)//800*800].reshape(-1, 800)**2, axis=1))
    env = np.log1p(env * 80)
    if len(env) < 75 or env.max() < .05:
        raise ValueError("No usable audio for an automatic hook")

    def score(i):
        w = env[i:i+75]
        return (w.mean() + .65 * np.abs(np.diff(w)).mean() + .35 * w.std()
                + .2 * w[:15].mean() - .18 * (w[0]+w[-1]) + .15*i/len(env))
    candidates = range(5, min(len(env), int(seconds*10))-75+1)
    return max(candidates, key=score, default=0)/10


def style(path, start=None, *, encoder="h264_nvenc", body=0):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular Short")
    before = path.stat()
    data = info(path)
    fmt = data["format"]
    if fmt.get("tags", {}).get("comment", "").startswith(MARK + " "):
        return False
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = [s for s in data["streams"] if s["codec_type"] == "audio"]
    seconds = float(video.get("duration", fmt["duration"]))
    if not audio or video["height"] <= video["width"] or not 7.5 <= seconds-body <= 172:
        raise ValueError("Short needs editorial review for format or duration")
    if start is None:
        start = reaction_start(path, seconds)
    if not 0 <= start <= seconds-7.5+.001 or not 0 <= body < seconds:
        raise ValueError("Invalid opening cue")
    start = round(start*30)/30
    w,h = video["width"],video["height"]
    filters = []
    for i, length in enumerate((7.5, .5, seconds-body)):
        frames = round(length*30)
        filters.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps=30,scale={w}:{h},setsar=1,format=yuv420p,"
                       "tpad=stop_mode=clone:stop_duration=0.2,"
                       f"trim=end_frame={frames},setpts=N/(30*TB)[v{i}]")
    filters.append("[v0][v1][v2]concat=n=3:v=1:a=0[out]")
    maps = ["-map","[out]"]
    for j, stream in enumerate(audio):
        layout = "mono" if stream["channels"] == 1 else "stereo"
        for i, length in enumerate((7.5,.5,seconds-body)):
            source = f"{i}:a:{0 if i==1 else j}"
            fade = ",afade=in:d=0.008,afade=out:st=7.49:d=0.01" if i==0 else ""
            filters.append(f"[{source}]aresample=48000,aformat=channel_layouts={layout},"
                           f"apad,atrim=duration={length},asetpts=N/SR/TB{fade}[a{j}_{i}]")
        filters.append(f"[a{j}_0][a{j}_1][a{j}_2]concat=n=3:v=0:a=1,"
                       f"apad,atrim=duration={seconds-body+8},asetpts=N/SR/TB[m{j}]")
        maps += ["-map",f"[m{j}]"]
    quality = ["-preset","p3","-cq","18","-b:v","0"] if encoder=="h264_nvenc" else ["-preset","veryfast","-crf","17"]
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".intro-") as tmp:
        result = Path(tmp)/"edit.mp4"
        cmd = ["ffmpeg","-nostdin","-v","error","-xerror","-ss",str(start),"-t","7.5",
               "-threads","4","-i",str(path),"-i",str(EFFECT),"-ss",str(body),"-threads","6","-i",str(path),
               "-filter_complex",";".join(filters),*maps,"-c:v",encoder,*quality,"-c:a","aac","-b:a","192k",
               "-metadata",f"comment={MARK} {start:.3f} {seconds:.3f} {before.st_size}",
               "-movflags","+faststart",str(result)]
        subprocess.run(cmd,check=True,timeout=480)
        final = info(result)
        v = final["streams"][0]
        if (abs(float(v["duration"])-(seconds-body+8))>.07 or
                len(final["streams"])!=1+len(audio) or (v["width"],v["height"])!=(w,h)
                or any(abs(float(s["duration"])-float(v["duration"]))>.12 for s in final["streams"][1:])
                or not final["format"]["tags"]["comment"].startswith(MARK+" ")):
            lengths = [s.get("duration") for s in final["streams"]]
            raise ValueError(f"Intro verification failed: {seconds} -> {lengths}")
        if path.stat().st_mtime_ns != before.st_mtime_ns or path.stat().st_size != before.st_size:
            raise ValueError("Short changed during render")
        result.replace(path)
    return True
