# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Extra signals from the sound and the picture, no AI chat model needed.
  sounds(): laughter, crowd (applause and cheering), shouting, bangs (gunshots and explosions), per second, from YAMNet (Apache-2.0).
  motion(): how much the picture changes each second, and where scene cuts happen."""
import csv, os, shutil, subprocess, threading
from pathlib import Path
from .video_gpu import accelerated
import numpy as np
from .config import DATA, FFMPEG
from .workload import watched_ffmpeg

DIR = Path(os.environ.get("CLIPSURGE_SOUND_DIR") or (DATA / "models" / "sound")); _S = {}; _lock = threading.Lock()
GROUPS = {"laugh": ["Laughter", "Giggle", "Snicker", "Belly laugh", "Chuckle, chortle"],
          "crowd": ["Applause", "Clapping", "Cheering", "Crowd", "Hubbub, speech noise, speech babble"],
          "shout": ["Screaming", "Shout", "Yell", "Bellow", "Whoop", "Battle cry"],
          "bang": ["Gunshot, gunfire", "Explosion", "Machine gun", "Burst, pop", "Fusillade"]}

def _load():
    with _lock:
        if _S: return _S
        if not (DIR / "yamnet.onnx").exists():
            from huggingface_hub import hf_hub_download
            DIR.mkdir(parents=True, exist_ok=True)
            for f in ("yamnet.onnx", "yamnet_class_map.csv"): shutil.copy(hf_hub_download("zeropointnine/yamnet-onnx", f), DIR / f)
        import onnxruntime as ort
        names = [r[2] for r in list(csv.reader(open(DIR / "yamnet_class_map.csv", encoding="utf-8")))[1:]]
        _S.update(sess=ort.InferenceSession(str(DIR / "yamnet.onnx"), providers=["CPUExecutionProvider"]),
                  idx={g: [names.index(n) for n in ns if n in names] for g, ns in GROUPS.items()}); return _S

def sounds(wav_path, duration=None):
    """{'laugh','crowd','shout','bang': array per second in 0..1}. wav: 16 kHz mono."""
    import wave
    s = _load(); name = s["sess"].get_inputs()[0].name
    CH = 16000 * 600                     # 10 minutes at a time (exactly 1250 steps of 0.48 s), so a 24 hour stream fits in memory
    with wave.open(str(wav_path)) as w:
        total = w.getnframes(); n = int(duration or total / 16000) + 1
        out = {g: np.zeros(n) for g in s["idx"]}
        for off in range(0, total, CH):
            a = np.frombuffer(w.readframes(CH), dtype=np.int16).astype(np.float32) / 32768
            if len(a) < 16000: break
            sc = s["sess"].run(None, {name: a})[0]                                               # one row per 0.48 s
            t = np.minimum((off / 16000 + np.arange(len(sc)) * 0.48).astype(int), n - 1)
            for g, ix in s["idx"].items():
                np.maximum.at(out[g], t, sc[:, ix].max(axis=1))
    return out

@accelerated
def motion(video, duration, fps=2):
    """(change per second 0..1, scene-cut seconds). Reads the picture at 64x36 grey, so it is cheap even for 4K."""
    command = [FFMPEG, "-v", "error", "-nostdin", "-i", str(video), "-an",
               "-vf", f"fps={fps},scale=64:36:flags=area,format=gray", "-f", "rawvideo", "-"]
    prev, diffs = None, []
    fs = 64 * 36
    with watched_ffmpeg(command, "Motion analysis", stderr=subprocess.DEVNULL,
                        **__import__('clipsurge.osx', fromlist=['bg']).bg()) as (process, advance):
        while data := process.stdout.read(fs):
            if len(data) != fs:
                raise RuntimeError("Incomplete motion frame")
            advance()
            frame = np.frombuffer(data, dtype=np.uint8).astype(np.float32)
            if prev is not None:
                diffs.append(float(np.abs(frame - prev).mean()) / 255)
            prev = frame
    if process.returncode or prev is None:
        raise RuntimeError("FFmpeg failed during motion analysis")
    d = np.array(diffs) if diffs else np.zeros(1)
    n = int(duration) + 1; per = np.zeros(n); cnt = np.zeros(n)
    for i, v in enumerate(d):
        k = min(n - 1, int((i + 1) / fps)); per[k] = max(per[k], v); cnt[k] += 1
    med = np.median(d) + 1e-4; cuts = [int((i + 1) / fps) for i, v in enumerate(d) if v > max(0.12, 6 * med)]
    return per, cuts

VISUAL_CACHE_VERSION = 2


def _frame_signals(frames, fps):
    arr = np.asarray(frames, dtype=np.float32)
    t_cnt, h, w, _ = arr.shape
    gray = arr.mean(axis=3) / 255.0
    lum = gray.mean(axis=(1, 2))
    g_std = gray.std(axis=(1, 2))

    # Letterbox: dark top & bottom bands with active middle picture
    bh = max(2, int(h * 0.11))
    top_m, top_s = gray[:, :bh, :].mean(axis=(1, 2)), gray[:, :bh, :].std(axis=(1, 2))
    bot_m, bot_s = gray[:, -bh:, :].mean(axis=(1, 2)), gray[:, -bh:, :].std(axis=(1, 2))
    mid_s = gray[:, bh:-bh, :].std(axis=(1, 2))
    letterbox = ((top_m < 0.08) & (top_s < 0.05) & (bot_m < 0.08) & (bot_s < 0.05) & (mid_s > 0.07)).astype(np.float32)

    # Frame-to-frame diff
    diffs = np.zeros(t_cnt, dtype=np.float32)
    diffs[1:] = np.abs(gray[1:] - gray[:-1]).mean(axis=(1, 2))

    # Corner HUD stability vs rolling median (30s window)
    ch, cw = max(2, int(h * 0.18)), max(2, int(w * 0.18))
    corners = np.concatenate([
        gray[:, :ch, :cw].reshape(t_cnt, -1),
        gray[:, :ch, -cw:].reshape(t_cnt, -1),
        gray[:, -ch:, :cw].reshape(t_cnt, -1),
        gray[:, -ch:, -cw:].reshape(t_cnt, -1),
    ], axis=1)
    hud_var = np.zeros(t_cnt, dtype=np.float32)
    win = max(5, int(30 * fps))
    for i in range(t_cnt):
        a, b = max(0, i - win // 2), min(t_cnt, i + win // 2 + 1)
        med_c = np.median(corners[a:b], axis=0)
        hud_var[i] = float(np.abs(corners[i] - med_c).mean())

    # Static / menu / loading screen: nearly frozen for >=2s or uniform blank screen
    static_raw = (diffs < 0.008) & (np.roll(diffs, 1) < 0.008)
    static_raw[0] = False
    blank = g_std < 0.045
    menu_f = np.where(static_raw | blank, 1.0, 0.0).astype(np.float32)

    # Sudden luminance / color-channel spike vs 3s local median, damped if continuous camera pan
    flash_f = np.zeros(t_cnt, dtype=np.float32)
    sw = max(3, int(3 * fps))
    rgb_mean = arr.mean(axis=(1, 2)) / 255.0
    for i in range(1, t_cnt):
        a, b = max(0, i - sw), min(t_cnt, i + sw + 1)
        base_l = float(np.median(lum[a:b]))
        base_rgb = np.median(rgb_mean[a:b], axis=0)
        ljump = abs(float(lum[i]) - base_l)
        cjump = float(np.abs(rgb_mean[i] - base_rgb).max())
        raw = max(ljump * 3.0, cjump * 2.5)
        if raw > 0.18 and menu_f[i] < 0.5:
            # Dampen if sustained uniform camera panning (high diff across neighbors too)
            pan = float(np.median(diffs[max(0, i - 2):min(t_cnt, i + 3)]))
            flash_f[i] = float(np.clip(raw - 0.5 * pan, 0.0, 1.0))

    return letterbox, hud_var, menu_f, flash_f


def _visual_summary(signals, duration, fps):
    letterbox, hud_var, menu_f, flash_f = signals
    t_cnt = len(hud_var)
    n = max(1, int(duration if duration is not None else t_cnt / fps) + 1)
    out = {key: np.zeros(n, dtype=np.float32) for key in ("cutscene", "menu", "flash")}
    if t_cnt < 2:
        return out
    hud_base = float(np.percentile(hud_var, 40)) + 1e-4
    hud_shift = np.clip((hud_var - max(0.06, 2.0 * hud_base)) * 4.0, 0.0, 1.0)
    cut_f = np.where(menu_f > 0.5, 0.0, np.maximum(letterbox, hud_shift * 0.85)).astype(np.float32)

    seconds = np.minimum(n - 1, (np.arange(t_cnt) / fps).astype(np.intp))
    for key, values in zip(out, (cut_f, menu_f, flash_f)):
        np.maximum.at(out[key], seconds, values)
    return out

def analyze_frames(frames, duration=None, fps=1):
    """Analyze RGB frames in batches, retaining context across batch boundaries."""
    from itertools import islice

    context = max(max(5, int(30 * fps)) // 2, max(3, int(3 * fps)), 3)
    batch_size = max(120, context)
    stream = iter(frames)
    frames = list(islice(stream, batch_size + context))
    offset = 0
    signals = []
    while offset < len(frames):
        end = min(offset + batch_size, len(frames))
        signals.append(tuple(values[offset:end].copy() for values in _frame_signals(frames, fps)))
        if end == len(frames):
            break
        boundary = end - context
        frames = frames[boundary:] + list(islice(stream, batch_size))
        offset = context
    merged = tuple(np.concatenate(parts) for parts in zip(*signals)) if signals else ([], [], [], [])
    return _visual_summary(merged, duration, fps)


@accelerated
def visual_states(video, duration, fps=1):
    """Decode one low-resolution stream and discard frames after each batch."""
    width, height = 160, 90
    frame_bytes = width * height * 3
    command = [
        FFMPEG, "-v", "error", "-nostdin", "-i", str(video), "-an",
        "-vf", f"fps={fps},scale={width}:{height}:flags=area,format=rgb24",
        "-threads", "1", "-f", "rawvideo", "-",
    ]
    with watched_ffmpeg(command, "Visual analysis", stderr=subprocess.DEVNULL,
                        **__import__('clipsurge.osx', fromlist=['bg']).bg()) as (process, advance):
        def frames():
            while data := process.stdout.read(frame_bytes):
                advance()
                if len(data) != frame_bytes:
                    raise RuntimeError("Incomplete frame during visual analysis")
                yield np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)

        try:
            result = analyze_frames(frames(), duration=duration, fps=fps)
        finally:
            # A reader failure must not leave FFmpeg blocked writing to the pipe.
            process.stdout.close()
        if process.wait():
            raise RuntimeError("FFmpeg failed during visual analysis")
        return result
