# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Run `pip check` and fail on any problem except the one known, intentional line (see requirements-ocr.txt)."""
import re, subprocess, sys
KNOWN = [re.compile(r"^rapidocr-onnxruntime \S+ requires opencv-python, which is not installed\.$"),
         re.compile(r"^mediapipe \S+ requires (opencv-contrib-python|sounddevice)(~=\S+)?, which is not installed\.$")]   # see requirements-lips.txt
out = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True).stdout.strip().splitlines()
bad = [l for l in out if l.strip() and not l.startswith("No broken requirements") and not any(k.match(l.strip()) for k in KNOWN)]
for l in out: print(("ok (expected)  " if l not in bad else "PROBLEM        ") + l)
sys.exit(1 if bad else 0)
