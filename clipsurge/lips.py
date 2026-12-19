# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Lip reading for cut-to-speaker: how much each face is really talking, frame by frame.

MediaPipe's face landmark model (Apache-2.0, 3.7 MB, downloaded on first use and checked against its SHA-256) finds the
inner lips of every face. Talking makes the gap between the lips open and close several times a second, in time with
the sound. Drinking, lip biting, a hand on the mouth or a nod do not, so they score low. Optional: when MediaPipe is not
installed, cut-to-speaker falls back to the older movement method."""
from .video_gpu import accelerated
from .workload import watched_ffmpeg
import subprocess, time
import numpy as np
from .config import DATA, FFMPEG

URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
_SHA = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
PATH = DATA / "models" / "face_landmarker.task"
RATE = 15.0            # lip frames per second (syllables come 3-6 times a second)
DET_W = 1280

def available():
    try:
        import mediapipe  # noqa: F401
        from mediapipe.tasks.python import vision  # noqa: F401
        return True
    except Exception:
        return False

def ensure(log=None):
    import hashlib
    if PATH.exists(): return PATH
    try:
        import httpx
        from . import netssl
        PATH.parent.mkdir(parents=True, exist_ok=True); tmp = PATH.with_suffix(".part")
        log and log("Downloading the lip model (4 MB, once)")
        with httpx.stream("GET", URL, follow_redirects=True, timeout=120, verify=netssl.context()) as r:
            r.raise_for_status(); h = hashlib.sha256()
            with open(tmp, "wb") as f:
                for b in r.iter_bytes(1 << 16): f.write(b); h.update(b)
        if h.hexdigest() != _SHA:
            tmp.unlink(missing_ok=True); log and log("Lip model download did not match its checksum; not used"); return None
        tmp.replace(PATH); return PATH
    except Exception as e:
        log and log(f"Lip model not available ({type(e).__name__})"); return None

def _landmarker():
    from mediapipe.tasks.python import vision, BaseOptions
    opt = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(PATH)), running_mode=vision.RunningMode.VIDEO,
                                       num_faces=6, min_face_detection_confidence=0.4, min_face_presence_confidence=0.4,
                                       min_tracking_confidence=0.4)
    return vision.FaceLandmarker.create_from_options(opt)

@accelerated
def measure(video, start, end, fw, fh, prog=None):
    """-> (frames, rate): frames[k] = list of (cx, cy, w, gap) per face in source pixels; gap = inner-lip opening / face height."""
    import mediapipe as mp
    w2 = min(DET_W, fw) // 2 * 2; h2 = int(fh * w2 / fw) // 2 * 2; sc = fw / w2
    command = [FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video),
                          "-vf", f"fps={RATE},scale={w2}:{h2}", "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    lm = _landmarker(); out = []; total = max(1, int((end - start) * RATE)); k = 0
    with watched_ffmpeg(command, "Speaker detection") as (p, advance):
        try:
            while True:
                buf = p.stdout.read(w2 * h2 * 3)
                advance()
                if len(buf) < w2 * h2 * 3: break
                r = lm.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.frombuffer(buf, np.uint8).reshape(h2, w2, 3)),
                                        int(k * 1000 / RATE))
                row = []
                for f in r.face_landmarks:
                    xs = [q.x for q in f]; ys = [q.y for q in f]
                    fh_ = abs(f[152].y - f[10].y) + 1e-6
                    row.append(((min(xs) + max(xs)) / 2 * w2 * sc, (min(ys) + max(ys)) / 2 * h2 * sc, (max(xs) - min(xs)) * w2 * sc,
                                abs(f[14].y - f[13].y) / fh_))
                out.append(row); k += 1
                if prog and k % 30 == 0: prog(min(1.0, k / total))
        finally:
            try: lm.close()
            except Exception: pass
            p.stdout.close(); p.wait()
    return out, RATE

def _hp(v, k):
    m = np.isnan(v); v2 = np.where(m, np.nanmean(v) if (~m).any() else 0.0, v)
    return v2 - np.convolve(v2, np.ones(k) / k, mode="same"), m

def envelope(video, start, end, n, rate):
    sr = 16000
    pcm = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video), "-vn", "-ac", "1",
                          "-ar", str(sr), "-f", "s16le", "-"], capture_output=True).stdout
    x = np.frombuffer(pcm, np.int16).astype(np.float32); hop = int(sr / rate)
    e = np.array([np.sqrt(np.mean(x[k * hop:(k + 1) * hop] ** 2)) if (k + 1) * hop <= len(x) else 0.0 for k in range(n)])
    return np.log(e + 30.0)

def talk(a, frames, rate, env, fps):
    """Talking score per face (speaker.analyse ids) per analysis frame (fps). Score = how much the lips open and close
    (in a 1 s window) times how well that follows the sound (2 s window). NaN where the face is not seen."""
    ids, n = a["ids"], a["n"]; m = len(frames)
    gap = {i: np.full(m, np.nan) for i in ids}
    for k, row in enumerate(frames):
        f6 = int(k / rate * fps)
        for cx, cy, w, g in row:
            best, bd = None, 1e9
            for i in ids:
                tk = a["tracks"][i]; near = [f for f in (f6, f6 - 1, f6 + 1, f6 - 2, f6 + 2) if f in tk]
                if not near: continue
                x, y, bw, bh = tk[near[0]]; d = abs(cx - (x + bw / 2)) + abs(cy - (y + bh / 2))
                if d < bd and d < 0.9 * max(bw, w): best, bd = i, d
            if best is not None and np.isnan(gap[best][k]): gap[best][k] = g
    k1, k2 = max(3, int(rate)), max(5, int(2 * rate))
    E, _ = _hp(np.asarray(env[:m], float), max(3, int(0.5 * rate)))
    out = {}
    for i in ids:
        v, miss = _hp(gap[i], max(3, int(0.5 * rate)))
        art = np.sqrt(np.convolve(v ** 2, np.ones(k1) / k1, mode="same"))
        syn = np.zeros(m)
        for s in range(0, m, max(1, int(rate / 2))):
            seg = slice(max(0, s - k2 // 2), min(m, s + k2 // 2))
            vv = v[seg]
            if vv.std() < 1e-6 or miss[seg].mean() > 0.5: continue
            cs = [np.corrcoef(vv, np.roll(E, lag)[seg])[0, 1] for lag in range(-4, 5)]
            syn[s:s + max(1, int(rate / 2))] = np.nanmax(cs) if np.isfinite(cs).any() else 0.0
        sc = art * (0.4 + np.clip(syn, 0, 0.8))
        sc[np.convolve(miss.astype(float), np.ones(k1) / k1, mode="same") > 0.6] = np.nan
        t6 = (np.arange(n) / fps * rate).astype(int).clip(0, m - 1)
        out[i] = sc[t6] * 100.0
    return out
