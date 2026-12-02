# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Who is talking, by voice. A small speaker-recognition model (WeSpeaker ResNet34, Apache-2.0, 25 MB, downloaded on
first use and checked against its SHA-256) turns each stretch of speech into a voice fingerprint; stretches with the same
voice are grouped. Used by cut-to-speaker so the picture only changes when the VOICE changes."""
import subprocess
from pathlib import Path
import numpy as np
from .config import DATA, FFMPEG

URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx"
SHA256 = "e9848563da86f263117134dfd7ad63c92355b37de492b55e325400c9d9c39012"
PATH = DATA / "models" / "speaker" / "resnet34_LM.onnx"
SR = 16000
WIN, HOP = 3.0, 1.0           # seconds of speech per fingerprint, and step (1.5 s windows were too noisy to group)
SAME = 0.40                   # cosine similarity above which two stretches are the same voice (3 s windows: same voice ~0.6, different ~0.15)
CONTEXT = 30.0                # seconds of extra audio on each side, so every voice has enough speech to be recognised
_sess = None

def ensure(log=None):
    """Path of the model, downloading it once. None when it cannot be had (then the old lip-only method is used)."""
    import hashlib
    if PATH.exists():
        return PATH
    try:
        import httpx
        from . import netssl
        PATH.parent.mkdir(parents=True, exist_ok=True); tmp = PATH.with_suffix(".part")
        log and log("Downloading the voice model (25 MB, once)")
        with httpx.stream("GET", URL, follow_redirects=True, timeout=120, verify=netssl.context()) as r:
            r.raise_for_status(); h = hashlib.sha256()
            with open(tmp, "wb") as f:
                for b in r.iter_bytes(1 << 16): f.write(b); h.update(b)
        if h.hexdigest() != SHA256:
            tmp.unlink(missing_ok=True); log and log("Voice model download did not match its checksum; not used"); return None
        tmp.replace(PATH); return PATH
    except Exception as e:
        log and log(f"Voice model not available ({type(e).__name__}); using lip movement only"); return None

def _session():
    global _sess
    if _sess is None:
        import onnxruntime as ort
        _sess = ort.InferenceSession(str(PATH), providers=["CPUExecutionProvider"])
    return _sess

_MEL = None
def _mel_banks(n_fft=512, n_mels=80, lo=20.0, hi=8000.0 - 400.0):
    """Kaldi-style triangular mel filters (high frequency 7600 Hz, like Kaldi's default -400)."""
    global _MEL
    if _MEL is None:
        mel = lambda f: 1127.0 * np.log(1 + f / 700.0)
        ml, mh = mel(lo), mel(hi); pts = np.linspace(ml, mh, n_mels + 2)
        freqs = mel(np.arange(n_fft // 2 + 1) * SR / n_fft)
        fb = np.zeros((n_mels, n_fft // 2 + 1), np.float32)
        for m in range(n_mels):
            l, c, r = pts[m], pts[m + 1], pts[m + 2]
            up = (freqs - l) / (c - l); down = (r - freqs) / (r - c)
            fb[m] = np.maximum(0, np.minimum(up, down))
        _MEL = fb
    return _MEL

def fbank(x):
    """80-dim log mel filterbank like Kaldi (25 ms frames, 10 ms shift, Povey window, pre-emphasis 0.97, no dither),
    from samples on the int16 scale, then mean-normalised over time as WeSpeaker expects."""
    fl, fs, nfft = 400, 160, 512
    if len(x) < fl: return np.zeros((0, 80), np.float32)
    n = 1 + (len(x) - fl) // fs
    idx = np.arange(fl)[None, :] + fs * np.arange(n)[:, None]
    fr = x[idx].astype(np.float64)
    fr = fr - fr.mean(axis=1, keepdims=True)
    fr = np.concatenate([fr[:, :1] - 0.97 * fr[:, :1], fr[:, 1:] - 0.97 * fr[:, :-1]], axis=1)
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(fl) / (fl - 1))) ** 0.85
    spec = np.abs(np.fft.rfft(fr * win, nfft)) ** 2
    f = np.log(np.maximum(spec @ _mel_banks().T, np.finfo(np.float32).eps)).astype(np.float32)
    return f - f.mean(axis=0, keepdims=True)

def audio(video, start, end):
    pcm = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video), "-vn", "-ac", "1",
                          "-ar", str(SR), "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(pcm, np.int16).astype(np.float32)          # int16 scale: the model was trained without normalising samples

def embed(chunks):
    out = []
    s = _session()
    for c in chunks:
        f = fbank(c)
        if len(f) < 50: out.append(None); continue
        e = s.run(None, {"feats": f[None]})[0][0]
        out.append(e / (np.linalg.norm(e) + 1e-9))
    return out

def windows(words, start, end):
    """Speech stretches inside [start, end) from the transcript words, cut into WIN-second windows."""
    spans = []
    for w in words:
        a, b = max(start, w["s"]), min(end, w["e"])
        if b <= a: continue
        if spans and a - spans[-1][1] < 0.35: spans[-1][1] = max(spans[-1][1], b)
        else: spans.append([a, b])
    out = []
    for a, b in spans:
        if b - a < 0.6: continue
        t = a
        while t < b - 0.6:
            out.append((t, min(b, t + WIN))); t += HOP
    return out

def cluster(embs, same=SAME):
    """Average-linkage grouping of voice fingerprints. Returns a label per fingerprint (-1 for none)."""
    idx = [k for k, e in enumerate(embs) if e is not None]
    lab = np.full(len(embs), -1)
    if not idx: return lab
    groups = [[k] for k in idx]; A = np.array([embs[k] for k in idx]); pos = {k: n for n, k in enumerate(idx)}; M = A @ A.T
    def sim(g, h): return float(M[np.ix_([pos[a] for a in g], [pos[b] for b in h])].mean())
    while len(groups) > 1:
        best, bi, bj = -2, -1, -1
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                s = sim(groups[i], groups[j])
                if s > best: best, bi, bj = s, i, j
        if best < same: break
        groups[bi] += groups[bj]; groups.pop(bj)
    groups.sort(key=len, reverse=True)
    for n, g in enumerate(groups):
        for k in g: lab[k] = n
    return lab

def diarize(video, start, end, words, log=None, duration=None):
    """[(t0, t1, voice)] in seconds from the clip start, or None when the voice model is not available.
    Voices heard in fewer than 2 windows are dropped (a laugh or a cough is not a new speaker)."""
    if not ensure(log): return None
    a0 = max(0.0, start - CONTEXT); a1 = end + CONTEXT if duration is None else min(duration, end + CONTEXT)
    x = audio(video, a0, a1)
    W = windows(words, a0, a1)
    if not W: return []
    chunks = [x[int((a - a0) * SR):int((b - a0) * SR)] for a, b in W]
    lab = cluster(embed(chunks))
    big = {l for l in set(lab.tolist()) if l >= 0 and (lab == l).sum() >= 2}
    return [(a - start, b - start, int(l)) for (a, b), l in zip(W, lab) if l in big and b > start and a < end]

def frames(turns, n, fps):
    """Voice per analysis frame (-1 = nobody / unknown): each frame takes the voice of the window centred nearest to it."""
    out = np.full(n, -1)
    if not turns: return out
    cen = np.array([(a + b) / 2 for a, b, _ in turns]); lab = np.array([l for *_, l in turns])
    for t in range(n):
        s = t / fps; k = int(np.argmin(np.abs(cen - s)))
        if turns[k][0] - 0.2 <= s <= turns[k][1] + 0.2: out[t] = lab[k]
    return out
