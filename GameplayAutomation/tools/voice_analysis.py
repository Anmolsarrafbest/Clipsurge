"""Speech timing from explicitly mapped isolated microphones, never the default mix."""
import os
from pathlib import Path
import subprocess
import sys
import numpy as np


def isolated(path, stream):
    if type(stream) is not int or stream < 0:
        raise ValueError("Explicit isolated audio stream required")
    raw = subprocess.check_output(["ffmpeg","-v","error","-nostdin","-i",str(path),
        "-map",f"0:a:{stream}","-ac","1","-ar","16000","-f","f32le","-"])
    return np.frombuffer(raw,dtype="<f4")


def transcribe(path, tracks, device="cuda"):
    if 0 in tracks.values() or set(tracks) != {"mic","friend"} or len(set(tracks.values())) != 2:
        raise ValueError("Map two distinct isolated microphone streams, never game audio")
    for folder in Path(sys.prefix,"Lib/site-packages/nvidia").glob("*/bin"):
        os.environ["PATH"] = str(folder)+os.pathsep+os.environ["PATH"]
    from faster_whisper import WhisperModel
    model = WhisperModel("medium",device=device,local_files_only=True,
                         compute_type="int8_float16" if device == "cuda" else "int8")
    words = []
    for speaker,stream in tracks.items():
        segments,_ = model.transcribe(isolated(path,stream),language="hi",word_timestamps=True,
                                      vad_filter=True,condition_on_previous_text=False)
        words.extend((w.start,w.end,speaker,w.word.strip()) for s in segments for w in s.words or [])
    return sorted(words)
