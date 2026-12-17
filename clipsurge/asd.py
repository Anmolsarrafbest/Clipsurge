# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Who is talking, by watching and listening at the same time.

LR-ASD (Liao et al., IJCV 2025; MIT licence, code and weights by the authors; ONNX export by the DeepTalk-ASD project,
MIT) looks at 112x112 grey crops of one face, 25 times a second, together with the sound's MFCCs, and gives a score per
frame: above 0 means this face is the one speaking. It learned real speech from thousands of hours of video, so lip
biting, chewing, drinking or a nod do not count, and a face that talks while the sound is someone else's does not either.

Three small model files (3.3 MB together) are downloaded on first use and checked against their SHA-256."""
from .video_gpu import accelerated
from .workload import watched_ffmpeg
import subprocess
import numpy as np
from .config import DATA, FFMPEG

FPS = 25
CROP = 112
BASE = "https://media.githubusercontent.com/media/huyyxy/DeepTalk-ASD/f33d15e0bf2a565a82e25936dca7e67d9eaf8066/weights/"
FILES = {"audio_frontend.onnx": "a1b55df7105fb730196b527f3e5c8d39f4ab38013a21d01c15404e870a8a5cb3",
         "visual_frontend.onnx": "af8e213b148d573008c14068ebb6255779b2cce1fef56416e276bd5f49ca6e29",
         "av_backend.onnx": "13ec6c03885e104b7bca0f30b0574f0e3ffc896ca6a7b9d71e75ca413c75eb55"}
DIR = DATA / "models" / "lr-asd"
DURATIONS = [1, 1, 1, 2, 2, 2, 3, 3, 4, 5, 6]     # scoring windows in seconds, as the authors score (short ones count more)
_sess = None

def ensure(log=None):
    import hashlib
    if all((DIR / f).exists() for f in FILES): return True
    try:
        import httpx
        from . import netssl
        DIR.mkdir(parents=True, exist_ok=True)
        log and log("Downloading the speaker model (3 MB, once)")
        for f, sha in FILES.items():
            if (DIR / f).exists(): continue
            r = httpx.get(BASE + f, follow_redirects=True, timeout=120, verify=netssl.context()); r.raise_for_status()
            if hashlib.sha256(r.content).hexdigest() != sha:
                log and log("Speaker model download did not match its checksum; not used"); return False
            (DIR / f).write_bytes(r.content)
        return True
    except Exception as e:
        log and log(f"Speaker model not available ({type(e).__name__})"); return False

def _sessions():
    global _sess
    if _sess is None:
        import onnxruntime as ort
        o = ort.SessionOptions(); o.log_severity_level = 3
        _sess = {k: ort.InferenceSession(str(DIR / f"{k}.onnx"), o, providers=["CPUExecutionProvider"])
                 for k in ("audio_frontend", "visual_frontend", "av_backend")}
    return _sess

# ---------------------------------------------------------------- sound features
def _mel(nfilt, nfft, sr):
    hz2mel = lambda h: 2595 * np.log10(1 + h / 700.0); mel2hz = lambda m: 700 * (10 ** (m / 2595.0) - 1)
    pts = mel2hz(np.linspace(hz2mel(0), hz2mel(sr / 2), nfilt + 2))
    bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((nfilt, nfft // 2 + 1))
    for j in range(nfilt):
        for i in range(bins[j], bins[j + 1]): fb[j, i] = (i - bins[j]) / (bins[j + 1] - bins[j])
        for i in range(bins[j + 1], bins[j + 2]): fb[j, i] = (bins[j + 2] - i) / (bins[j + 2] - bins[j + 1])
    return fb

def _dct(n, k):
    """Orthonormal DCT-II matrix (first k rows), same as scipy's dct(type=2, norm="ortho")."""
    m = np.cos(np.pi * np.arange(k)[:, None] * (2 * np.arange(n)[None, :] + 1) / (2 * n)) * np.sqrt(2.0 / n)
    m[0] /= np.sqrt(2.0)
    return m

def _medfilt(v, k):
    """Median over a k-wide window, zero-padded at the ends like scipy.signal.medfilt."""
    h = k // 2; p = np.concatenate([np.zeros(h), v, np.zeros(h)])
    return np.median(np.lib.stride_tricks.sliding_window_view(p, k), axis=1)

def mfcc(x, sr=16000):
    """13 MFCCs every 10 ms (25 ms windows), computed the way the model was trained (python_speech_features defaults:
    pre-emphasis 0.97, 26 mel filters, 512-point FFT, lifter 22, first coefficient replaced by the log frame energy)."""
    x = np.asarray(x, np.float64)
    x = np.append(x[0], x[1:] - 0.97 * x[:-1])
    fl, fs, nfft = int(round(0.025 * sr)), int(round(0.010 * sr)), 512
    n = 1 + int(np.ceil((len(x) - fl) / fs)) if len(x) > fl else 1
    x = np.concatenate([x, np.zeros(max(0, (n - 1) * fs + fl - len(x)))])
    fr = x[np.arange(fl)[None, :] + fs * np.arange(n)[:, None]]
    ps = np.abs(np.fft.rfft(fr, nfft)) ** 2 / nfft
    energy = ps.sum(1); energy[energy == 0] = np.finfo(float).eps
    feat = ps @ _mel(26, nfft, sr).T; feat[feat == 0] = np.finfo(float).eps
    c = np.log(feat) @ _dct(26, 13).T
    c = c * (1 + 11 * np.sin(np.pi * np.arange(13) / 22))
    c[:, 0] = np.log(energy)
    return c.astype(np.float32)

def sound(video, start, end, sr=16000):
    pcm = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video), "-vn", "-ac", "1",
                          "-ar", str(sr), "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(pcm, np.int16).astype(np.float32)

# ---------------------------------------------------------------- face crops
def _edge_medfilt(v, k):
    """Median filter that repeats the edge values instead of zeros (zeros would drag boxes to the corner at the ends)."""
    h = k // 2; p = np.concatenate([np.full(h, v[0]), v, np.full(h, v[-1])])
    return np.median(np.lib.stride_tricks.sliding_window_view(p, k), axis=1)

def _boxes25(track, n6, fps6, n25):
    """Face box (x, y, w, h) for every 25 fps frame, from the 6 fps track: filled in between, then smoothed."""
    fr = sorted(track); out = np.full((n25, 4), np.nan)
    if not fr: return out
    t6 = np.array(fr) / fps6; B = np.array([track[f] for f in fr], float)
    t25 = np.arange(n25) / FPS
    seen = np.zeros(n25, bool)
    for k in range(n25):        # only frames near a real detection (a face that left the shot gets no crop)
        d = np.min(np.abs(t6 - t25[k])); seen[k] = d <= 0.6
    for c in range(4): out[:, c] = np.interp(t25, t6, B[:, c])
    if n25 >= 13:
        for c in range(4): out[:, c] = _edge_medfilt(out[:, c], 13)
    out[~seen] = np.nan
    return out

def _crop(gray, box):
    """The authors' crop: a square around the face, widened (more room below the centre, for the mouth), 224 then the
    middle 112, grey."""
    import cv2
    x, y, w, h = box; s = max(w, h) / 2; cx, cy = x + w / 2, y + h / 2; cs = 0.4
    pad = int(s * (1 + 2 * cs)) + 1
    g = cv2.copyMakeBorder(gray, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=110)
    my, mx = cy + pad, cx + pad
    f = g[int(my - s):int(my + s * (1 + 2 * cs)), int(mx - s * (1 + cs)):int(mx + s * (1 + cs))]
    if f.size == 0: return None
    f = cv2.resize(f, (224, 224))
    return f[56:168, 56:168]

@accelerated
def crops(video, start, end, fw, fh, boxes):
    """{face: (frames, 112, 112) uint8 and a seen-mask}, reading the clip once at 25 fps in grey."""
    n = boxes[next(iter(boxes))].shape[0] if boxes else 0
    out = {i: np.zeros((n, CROP, CROP), np.uint8) for i in boxes}; ok = {i: np.zeros(n, bool) for i in boxes}
    command = [FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video), "-an",
                          "-frames:v", str(n), "-vf", f"fps={FPS}", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    k = 0
    with watched_ffmpeg(command, "Face crops") as (p, advance):
        while k < n:
            buf = p.stdout.read(fw * fh)
            advance()
            if len(buf) < fw * fh: break
            g = np.frombuffer(buf, np.uint8).reshape(fh, fw)
            for i, B in boxes.items():
                if not np.isnan(B[k, 0]):
                    c = _crop(g, B[k])
                    if c is not None and c.shape == (CROP, CROP): out[i][k] = c; ok[i][k] = True
            k += 1
    return out, ok

# ---------------------------------------------------------------- scoring
def score(face_crops, mf):
    """Speaking score per 25 fps frame for one face (> 0 = talking)."""
    S = _sessions(); n = len(face_crops)
    n = min(n, len(mf) // 4)
    if n < FPS // 2: return np.full(len(face_crops), np.nan)
    V = face_crops[:n].astype(np.float32); A = mf[:n * 4]
    ae = np.zeros((n, 128), np.float32); ve = np.zeros((n, 128), np.float32); CH = 6 * FPS
    for v0 in range(0, n, CH):         # the front ends see 6 s at a time; only the light back end runs per window
        m = min(CH, n - v0)
        ae[v0:v0 + m] = S["audio_frontend"].run(None, {"audio_feature": A[v0 * 4:(v0 + m) * 4][None]})[0][0][:m]
        ve[v0:v0 + m] = S["visual_frontend"].run(None, {"visual_feature": V[v0:v0 + m][None]})[0][0][:m]
    tot = np.zeros(n); cnt = np.zeros(n)
    for d in DURATIONS:
        L = d * FPS
        for s0 in range(0, n, L):
            s1 = min(n, s0 + L)
            if s1 - s0 < 3: continue
            sc = S["av_backend"].run(None, {"audio_embed": ae[s0:s1][None], "visual_embed": ve[s0:s1][None]})[0]
            tot[s0:s1] += sc[:s1 - s0]; cnt[s0:s1] += 1
    r = tot / np.maximum(cnt, 1)
    r = np.convolve(np.pad(r, 2, mode="edge"), np.ones(5) / 5, mode="valid")       # +-2 frames, as the authors smooth
    out = np.full(len(face_crops), np.nan); out[:n] = r
    return out

def talk(video, start, end, fw, fh, a, fps6, prog=None):
    """Talking probability (0-1) per face per analysis frame, for speaker.decide_lips. NaN where the face is not seen."""
    n6 = a["n"]; n25 = int(round((end - start) * FPS))
    boxes = {i: _boxes25(a["tracks"][i], n6, fps6, n25) for i in a["ids"]}
    C, ok = crops(video, start, end, fw, fh, boxes)
    if prog: prog(0.5)
    mf = mfcc(sound(video, start, end))
    out = {}
    for k, i in enumerate(a["ids"]):
        s = score(C[i], mf); s[~ok[i]] = np.nan
        p = 1 / (1 + np.exp(-s))                                   # logit -> probability of talking
        t25 = np.minimum((np.arange(n6) / fps6 * FPS).astype(int), n25 - 1)
        w = 2                                                       # average the 25 fps scores around each analysis frame
        out[i] = np.array([np.nanmean(p[max(0, t - w):t + w + 1]) if np.isfinite(p[max(0, t - w):t + w + 1]).any() else np.nan for t in t25])
        if prog: prog(0.5 + 0.5 * (k + 1) / len(a["ids"]))
    return out
