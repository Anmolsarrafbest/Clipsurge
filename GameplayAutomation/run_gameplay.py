"""Build vertical reels from new recordings, using only local analysis."""
import argparse
import json
import msvcrt
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "AutoHighlights"))
from auto_highlights import detect, export
import game_presets

VIDEO_TYPES = {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi"}
IGNORE_FOLDERS = {"desktop", "transition effects"}
MIN_AGE_SECONDS = 600


def media_info(source):
    raw = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,width,height", "-of", "json", str(source)])
    return json.loads(raw)


def basename(value):
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip(".-")[:75] or "recording"


def motion_scores(source):
    command = ["ffmpeg","-v","error","-nostdin","-threads","4","-i",str(source),"-an",
               "-vf","fps=2,scale=96:54:flags=area,format=gray","-threads","1","-f","rawvideo","-"]
    values, previous = [], None
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        while data := process.stdout.read(96*54):
            if len(data) != 96*54:
                raise RuntimeError("Incomplete video frame")
            frame = np.frombuffer(data, dtype=np.uint8).reshape(54,96)[8:46,12:84]
            if previous is not None:
                delta = float(np.mean(cv2.absdiff(previous,frame)))
                values.append(delta if delta < 42 else delta * 0.55)
            else:
                values.append(0.0)
            previous = frame
        if process.wait():
            raise RuntimeError("Motion analysis failed")
    return np.asarray(values)


def audio_scores(source):
    process = subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(source),"-vn",
        "-ac","1","-ar","4000","-f","s16le","-"], check=True, capture_output=True)
    samples = np.frombuffer(process.stdout, dtype="<i2")
    samples = samples[:len(samples)//2000*2000].astype(np.float32).reshape(-1,2000)
    return np.sqrt(np.mean(samples*samples,axis=1))/32768


def scale_signal(signal):
    spread = float(np.percentile(signal,95) - np.median(signal))
    if spread < 1e-6:
        return np.zeros_like(signal)
    return np.clip((signal - np.median(signal)) / spread,0,2)


def general_candidates(source, has_audio, game):
    print(f"Scanning {game} for motion and audio peaks.", flush=True)
    motion = motion_scores(source)
    if len(motion) < 8:
        return []
    audio = audio_scores(source) if has_audio else np.zeros_like(motion)
    n = min(len(motion),len(audio)) if len(audio) else len(motion)
    motion = motion[:n]
    audio = audio[:n] if len(audio) else np.zeros(n)
    visual = scale_signal(motion)
    action = 0.55*visual + 0.45*np.convolve(visual,np.ones(5)/5,mode="same")
    sound = np.convolve(scale_signal(audio),np.ones(3)/3,mode="same")
    # For Genshin, sustained visual activity gets more weight than game music.
    visual_weight = 0.8 if "genshin" in game.casefold() else 0.65
    scores = visual_weight*action+(1-visual_weight)*sound
    candidates = []
    for index in np.argsort(scores)[::-1]:
        if scores[index] < 0.55 or motion[index] < 2 or index < 5 or index+3 >= n:
            continue
        when = int(index)/2
        if any(abs(when-row["time"]) < 8 for row in candidates):
            continue
        candidates.append({"time":when,"confidence":float(scores[index])})
        if len(candidates) == 15:
            break
    return sorted(candidates,key=lambda row:row["time"])


def run_recording(source, game, output, previous=None):
    info = media_info(source)
    duration = float(info["format"]["duration"])
    video = next((s for s in info["streams"] if s["codec_type"] == "video"),None)
    if not video or duration < 8:
        return "skipped", None
    normalized = " ".join(game.casefold().replace("-", " ").replace("_", " ").split())
    preset_game = {"delta force":"delta-force", "genshin impact":"genshin-impact", "fortnite":"fortnite"}.get(normalized)
    has_audio = any(stream["codec_type"] == "audio" for stream in info["streams"])
    if preset_game:
        if duration < game_presets.MIN_SECONDS or video["width"]*9 < video["height"]*5:
            return "skipped", None
        kills = []
        if preset_game == "delta-force" and video["width"]*9 == video["height"]*16:
            print("Scanning for masterDARK on the attacker side of the kill feed.", flush=True)
            template = cv2.imread(str(ROOT.parent/"AutoHighlights"/"masterdark-template.png"),cv2.IMREAD_GRAYSCALE)
            kills = detect(source,cv2.Laplacian(template,cv2.CV_32F))
        action = general_candidates(source,has_audio,game)
        selection = game_presets.plan(source,preset_game,duration,kills,action,previous)
        if not selection:
            return "no-highlights", None
        mode,title,start,length = selection
        output.mkdir(parents=True)
        final = output/"gameplay-reel.mp4"
        print(f"Preset: {mode}, source {start:.1f}s for {length}s.",flush=True)
        game_presets.render(source,final,start,length)
        actual = float(media_info(final)["format"]["duration"])
        if not game_presets.MIN_SECONDS <= actual <= game_presets.MAX_SECONDS + 0.05:
            raise RuntimeError(f"Preset render duration out of range: {actual:.2f}s")
        (output/"source.json").write_text(json.dumps({"source":str(source),"game":game,
            "mode":mode,"title":title,"start":start,"length":length},indent=2),encoding="utf-8")
        return "awaiting-upload", str(final)
    candidates = general_candidates(source,has_audio,game)
    mode = "motion-and-audio"
    if not candidates:
        return "no-highlights", None
    output.mkdir(parents=True)
    export(source,output,candidates,duration)
    reel = output/"delta-force-reel.mp4"
    if reel.exists():
        final = output / "gameplay-reel.mp4"
        reel.rename(final)
        (output/"source.json").write_text(json.dumps({"source":str(source),"game":game,"mode":mode},indent=2),encoding="utf-8")
        return "awaiting-upload", str(final)
    return "no-highlights", None


def save_state(state_path, state):
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state,indent=2),encoding="utf-8")
    tmp.replace(state_path)


def run_nightly(input_root, output_root, state_dir, minimum_age, allow_upload):
    import youtube_upload
    config = json.loads((ROOT/"config.json").read_text(encoding="utf-8-sig"))
    preview_only = {str(Path(name).resolve()).casefold() for name in config.get("preview_only", [])}
    privacy = config["youtube_privacy"]
    if privacy not in {"private","unlisted","public"}:
        raise ValueError("Invalid YouTube privacy setting")
    state_file = state_dir/"processed.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    found = processed = 0
    if not input_root.is_dir():
        raise FileNotFoundError(input_root)
    for source in sorted(input_root.rglob("*")):
        relative = source.relative_to(input_root)
        if len(relative.parts) < 2 or relative.parts[0].casefold() in IGNORE_FOLDERS:
            continue
        if source.suffix.casefold() not in VIDEO_TYPES or not source.is_file():
            continue
        stat = source.stat()
        if time.time() - stat.st_mtime < minimum_age:
            continue
        identity = str(source.resolve()).casefold()
        if identity in preview_only:
            continue
        version = [stat.st_size,stat.st_mtime_ns]
        if state.get(identity,{}).get("version") == version:
            continue
        found += 1
        game = relative.parts[0]
        target = output_root / basename(game) / (basename(source.stem)+"-"+uuid4().hex[:8])
        try:
            print(f"Processing {relative}",flush=True)
            prior = next((item.get("preset") for item in reversed(list(state.values()))
                          if item.get("game") == game and item.get("preset")),None)
            result,reel = run_recording(source,game,target,prior)
            metadata = json.loads((Path(reel).parent/"source.json").read_text(encoding="utf-8")) if reel else {}
            state[identity] = {"version":version,"status":result,"reel":reel,"game":game,"preset":metadata.get("mode")}
            save_state(state_file,state)
            if reel and allow_upload and youtube_upload.ready():
                state[identity]["status"] = "upload-started"
                save_state(state_file,state)
                try:
                    video_id = youtube_upload.upload(Path(reel),game,privacy)
                except Exception as exc:
                    state[identity]["status"] = "upload-needs-review"
                    save_state(state_file,state)
                    print(f"YouTube upload needs review ({type(exc).__name__}); check YouTube Studio before retrying.",file=sys.stderr,flush=True)
                    continue
                state[identity].update(status="uploaded",youtube_id=video_id)
                save_state(state_file,state)
                print(f"Uploaded ({privacy}): https://www.youtube.com/shorts/{video_id}",flush=True)
            elif reel and allow_upload:
                print("YouTube setup is pending. Reel saved locally.",flush=True)
            processed += 1
            print(f"{relative}: {state[identity]['status']}",flush=True)
        except Exception as exc:
            print(f"{relative}: failed; will retry next run: {exc}",file=sys.stderr,flush=True)
    if not found:
        print("No new settled gameplay recordings.",flush=True)
    elif processed < found:
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,default=Path(r"E:\Gaming Videos"))
    parser.add_argument("--output",type=Path,default=ROOT/"exports")
    parser.add_argument("--state",type=Path,default=ROOT/"state")
    parser.add_argument("--minimum-age",type=int,default=MIN_AGE_SECONDS)
    parser.add_argument("--local-only",action="store_true",help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.state.mkdir(parents=True,exist_ok=True)
    with (args.state/"run.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print("Another gameplay scan is already running.")
            return 0
        return run_nightly(args.input,args.output,args.state,args.minimum_age,not args.local_only)






if __name__ == "__main__":
    raise SystemExit(main())
