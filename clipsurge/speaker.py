# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Cut-to-speaker planning: who is talking, when, and a still crop box for each shot.

Idea: audio alone cannot say WHO talks on a single mic, so combine
  1. a speech mask from the transcript words (someone is talking),
  2. lip motion per person (frame difference around the mouth, minus head motion),
  3. hysteresis (min shot length, margin to switch) so the cut does not flicker.
Faces come from YuNet (OpenCV FaceDetectorYN, much better than Haar on small or turned faces),
Haar is the fallback when the model file is missing.
"""
from .video_gpu import accelerated
from .workload import watched_ffmpeg
import os, subprocess
from pathlib import Path
import cv2
import numpy as np
from .config import FFMPEG
from .render import _ENV

MODEL = Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"
FPS = 6.0           # analysis rate
DET_W = 1280        # detector width (faces in wide podcast shots are tiny)
MIN_SHOT = 1.6      # seconds a shot must last before we may cut again
SWITCH_RATIO = 1.35 # newcomer must beat the current speaker by this factor
SWITCH_HOLD = 0.5   # ... for this long
LIVE_MIN = 0.8      # a real face moves at least this much (frame diff, 0-255)
SMOOTH = 1.0        # seconds of lip motion averaged


def _detector(w, h):
    if MODEL.exists():
        try:
            return cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), 0.6, 0.3, 50)
        except Exception:
            pass
    return None


def _faces(det, cas, img):
    """-> list of dicts {box:(x,y,w,h), mouth:(x,y), eyes:(x,y)} in image pixels."""
    out = []
    if det is not None:
        _, f = det.detect(img)
        for r in (f if f is not None else []):
            x, y, w, h = r[:4]
            re, le, mr, ml = (r[4], r[5]), (r[6], r[7]), (r[10], r[11]), (r[12], r[13])
            out.append({"box": (x, y, w, h), "mouth": ((mr[0] + ml[0]) / 2, (mr[1] + ml[1]) / 2),
                        "eyes": ((re[0] + le[0]) / 2, (re[1] + le[1]) / 2)})
    elif cas is not None:
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        for x, y, w, h in cas.detectMultiScale(g, 1.15, 5, minSize=(24, 24)):
            out.append({"box": (x, y, w, h), "mouth": (x + w / 2, y + h * 0.75), "eyes": (x + w / 2, y + h * 0.38)})
    return out


def _roi(gray, cx, cy, hw, hh):
    H, W = gray.shape
    x1, x2 = int(max(0, cx - hw)), int(min(W, cx + hw))
    y1, y2 = int(max(0, cy - hh)), int(min(H, cy + hh))
    if x2 - x1 < 4 or y2 - y1 < 3:
        return None
    return x1, y1, x2, y2


def _motion(prev, cur, roi):
    if roi is None:
        return 0.0
    x1, y1, x2, y2 = roi
    a = cv2.resize(prev[y1:y2, x1:x2], (24, 12), interpolation=cv2.INTER_AREA).astype(np.float32)
    b = cv2.resize(cur[y1:y2, x1:x2], (24, 12), interpolation=cv2.INTER_AREA).astype(np.float32)
    # remove brightness drift so camera exposure changes do not read as lip movement
    return float(np.mean(np.abs((b - b.mean()) - (a - a.mean()))))


@accelerated
def analyse(video, start, end, fw, fh, words, prog=None):
    """Returns dict(times, ids, tracks, scores, speech, fw, fh). tracks[id] = list of (frame_idx, box)."""
    sw = DET_W if fw > DET_W else fw
    sh = int(round(fh * sw / fw / 2)) * 2
    det = _detector(sw, sh)
    cas = None if det is not None else cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    command = [FFMPEG, "-v", "error", "-ss", str(start), "-t", str(end - start), "-i", str(video),
                          "-vf", f"fps={FPS},scale={sw}:{sh}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    total = max(1, int((end - start) * FPS))
    centers = []                 # identity -> running (cx, cy, size) in detector pixels
    tracks = {}                  # identity -> {frame: (x,y,w,h) in source pixels}
    raw = []                     # per frame: {id: (mouth_motion, eye_motion)}
    last_box = {}                # identity -> (frame, face dict)
    prev = None
    cuts = [0]                   # first frame of every shot (camera cut = new shot)
    k = sw / fw
    n = 0
    with watched_ffmpeg(command, "Speaker detection", env=_ENV) as (p, advance):
        while True:
            buf = p.stdout.read(sw * sh * 3)
            advance()
            if len(buf) < sw * sh * 3:
                break
            img = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            cut = prev is not None and float(np.mean(np.abs(gray.astype(np.int16) - prev.astype(np.int16)))) > 28
            if cut:
                cuts.append(n)
                last_box.clear()     # a new camera angle: nobody carries over
            fs = _faces(det, cas, img)
            row = {}
            seen = set()
            for f in sorted(fs, key=lambda d: -d["box"][2] * d["box"][3]):
                x, y, w, h = f["box"]
                cx, cy = x + w / 2, y + h / 2
                # match to an identity by 2D position (people keep their seat); new seat -> new identity
                best, bd = None, 1.0
                for i, (ox, oy, os_) in enumerate(centers):
                    d = float(np.hypot(ox - cx, oy - cy)) / max(w, os_, 8)
                    if d < bd and i not in seen:
                        best, bd = i, d
                if best is None:
                    centers.append((cx, cy, w))
                    best = len(centers) - 1
                else:
                    ox, oy, os_ = centers[best]
                    centers[best] = (0.8 * ox + 0.2 * cx, 0.8 * oy + 0.2 * cy, 0.8 * os_ + 0.2 * w)
                seen.add(best)
                tracks.setdefault(best, {})[n] = (x / k, y / k, w / k, h / k)
                last_box[best] = (n, f)
            # people whose face was missed this frame keep their last box for up to 1.5 s
            for i, (fn, f) in list(last_box.items()):
                if i not in seen and n - fn <= int(3.0 * FPS):
                    seen.add(i)
            for i in seen:
                f = last_box[i][1]
                if prev is None or cut:
                    row[i] = None
                    continue
                x, y, w, h = f["box"]
                mx, my = f["mouth"]
                ex, ey = f["eyes"]
                hw, hh = max(5, w * 0.30), max(4, h * 0.17)
                row[i] = (_motion(prev, gray, _roi(gray, mx, my, hw, hh)),
                          _motion(prev, gray, _roi(gray, ex, ey, hw, hh)))
            raw.append(row)
            prev = gray
            n += 1
            if prog and n % 6 == 0:
                prog(min(1.0, n / total))
        p.stdout.close(); p.wait()
    ids = sorted(i for i in tracks if len(tracks[i]) >= 3)
    # drop faces that never move at all (paintings, posters, photos on the wall)
    live = {}
    for i in ids:
        v = [max(r[i]) for r in raw if r.get(i)]
        live[i] = float(np.percentile(v, 90)) if v else 0.0
    ids = [i for i in ids if live[i] >= LIVE_MIN]
    # lip score = mouth motion minus part of head motion
    sc = {i: np.full(n, np.nan) for i in ids}
    for t, row in enumerate(raw):
        for i in ids:
            v = row.get(i)
            if v:
                sc[i][t] = max(0.0, v[0] - 0.7 * v[1])
    # speech mask from transcript words
    times = np.arange(n) / FPS
    speech = np.zeros(n, bool)
    for w in words:
        a, b = w["s"] - start, w["e"] - start
        if b < 0 or a > end - start:
            continue
        speech[int(max(0, a) * FPS):int(min(end - start, b) * FPS) + 1] = True
    a = {"cuts": cuts, "times": times, "ids": ids, "tracks": {i: tracks[i] for i in ids}, "scores": sc,
         "speech": speech, "live": live, "n": n, "fw": fw, "fh": fh}
    # a "face" much bigger than the others in the same shot is a painting or poster, not a person
    med = {i: float(np.median([b[2] for b in tracks[i].values()])) for i in ids}
    bad = set()
    for s0, s1 in _shots(a):
        vis = [i for i in ids if _visible(a, s0, s1, i)]
        for i in vis:
            others = [med[j] for j in vis if j != i]
            if len(others) >= 2 and med[i] > 2.2 * float(np.median(others)):
                bad.add(i)
    bad |= fake_faces(a)
    if bad:
        a["ids"] = [i for i in ids if i not in bad]
        a["tracks"] = {i: a["tracks"][i] for i in a["ids"]}
    return a


def fake_faces(a):
    """Faces that are not people: a poster, painting or photo (the box stays exactly still while its lips never move;
    real people drift and the detector jitters on them), and faces printed on someone's clothes (smaller than a face
    right above them, about two face heights lower, in at least half of the frames they share)."""
    out = set(); ids = a["ids"]; T = a["tracks"]
    for i in ids:
        fr = sorted(T[i])
        if len(fr) < 3 * FPS: continue
        B = np.array([T[i][f] for f in fr], float); w = float(np.median(B[:, 2]))
        cx, cy = B[:, 0] + B[:, 2] / 2, B[:, 1] + B[:, 3] / 2
        still = max(np.std(cx), np.std(cy)) < 0.012 * w and np.std(B[:, 2]) < 0.015 * w
        lips = np.nanmedian(a["scores"][i]) if np.isfinite(a["scores"][i]).any() else 0.0
        if still and lips < 0.5: out.add(i)
    for i in ids:
        shared = printed = 0
        for f, (x, y, w, h) in T[i].items():
            above = [T[j][f] for j in ids if j != i and f in T[j]]
            if not above: continue
            shared += 1
            for X, Y, Wd, Hd in above:
                dx = abs((x + w / 2) - (X + Wd / 2)) / Wd; dy = ((y + h / 2) - (Y + Hd / 2)) / Hd
                if h <= 0.85 * Hd and 1.2 <= dy <= 2.8 and dx <= 0.8: printed += 1; break
        if shared >= 4 and printed >= 0.5 * shared: out.add(i)
    return out

def _shots(a):
    n, cuts = a["n"], a["cuts"] + [a["n"]]
    return [(cuts[k], cuts[k + 1]) for k in range(len(cuts) - 1) if cuts[k + 1] > cuts[k]]


def _visible(a, s, t, i):
    """Is person i really seen (detected, not just remembered) in frames [s, t)?"""
    c = sum(1 for f in a["tracks"].get(i, {}) if s <= f < t)
    return c >= 2 and c >= 0.25 * (t - s) or c >= 1 and t - s <= 2


def decide(a):
    """Active speaker per frame, decided shot by shot. -1 = nobody visible."""
    ids, n = a["ids"], a["n"]
    out = np.full(n, -1)
    if not ids or n == 0:
        return out
    win = max(2, int(SMOOTH * FPS))
    allv = np.concatenate([a["scores"][i][~np.isnan(a["scores"][i])] for i in ids] + [np.zeros(1)])
    scale = max(float(np.percentile(allv, 75)) if allv.size else 1.0, 0.5)
    sm = {i: np.convolve(np.nan_to_num(a["scores"][i], nan=0.0), np.ones(win) / win, mode="same") / scale for i in ids}
    cur = None
    last_switch = -999
    pending, pend_t = None, 0
    for s0, s1 in _shots(a):
        vis = [i for i in ids if _visible(a, s0, s1, i)]
        if not vis:
            cur = None
            continue
        if cur not in vis:      # new shot or the speaker left the frame: look ahead 1.5 s and pick the most active
            hz = min(s1, s0 + int(1.5 * FPS))
            cur = max(vis, key=lambda i: float(np.mean(sm[i][s0:hz])))
            last_switch, pending = s0, None
        for t in range(s0, s1):
            if len(vis) > 1 and a["speech"][t]:      # only cut while somebody is actually talking
                vals = {i: sm[i][t] for i in vis}
                top = max(vals, key=vals.get)
                if top != cur and vals[top] > SWITCH_RATIO * vals[cur] + 0.15:
                    if pending == top:
                        pend_t += 1
                    else:
                        pending, pend_t = top, 1
                    if pend_t >= SWITCH_HOLD * FPS and (t - last_switch) >= MIN_SHOT * FPS:
                        cur, last_switch, pending = top, t, None
                else:
                    pending = None
            out[t] = cur
    return out


VOICE_MIN_SHOT = 2.5    # with voices known, a shot lasts at least this long
VOICE_BLIP = 1.2        # a different voice for less than this ("yeah", "right") does not cut

def match_voices(a, vf):
    """Which face belongs to which voice. A face's lip motion while a voice talks is compared with that same face's
    motion while other voices talk, so a listener who fidgets all the time does not win. -> {voice: face}"""
    ids = a["ids"]; voices = sorted(v for v in set(vf.tolist()) if v >= 0)
    if not ids or not voices: return {}
    need = int(2 * FPS); out, used = {}, set()
    for v in sorted(voices, key=lambda v: -int((vf == v).sum())):     # the voice heard most picks first
        on, off = vf == v, (vf >= 0) & (vf != v)
        rank = {}
        for i in ids:
            if i in used: continue
            s = a["scores"][i]; ok = ~np.isnan(s)
            if (on & ok).sum() < 3: continue
            m_on = float(np.mean(s[on & ok]))
            if (off & ok).sum() >= need:      # other voices heard too: how much MORE this face moves when this voice talks
                rank[i] = (m_on + 0.5) / (float(np.mean(s[off & ok])) + 0.5) - 1.0
            else:                             # basically one voice in the clip: the face whose lips move most
                rank[i] = m_on
        if rank:
            best = max(rank, key=rank.get)
            if rank[best] > 0.1: out[v] = best; used.add(best)
    return out

def decide_voice(a, vf):
    """Active speaker per frame from voice turns: the camera changes only when the voice changes and stays changed."""
    n, ids = a["n"], a["ids"]; out = np.full(n, -1)
    face = match_voices(a, vf)
    if not face: return None, face
    blip, mins = int(VOICE_BLIP * FPS), int(VOICE_MIN_SHOT * FPS)
    # smooth the voice track: short other-voice stretches are ignored
    v = vf.copy(); k = 0
    while k < n:
        e = k
        while e < n and vf[e] == vf[k]: e += 1
        if vf[k] >= 0 and e - k < blip and k > 0: v[k:e] = v[k - 1]
        k = e
    cur, last = None, -999
    for s0, s1 in _shots(a):
        vis = [i for i in ids if _visible(a, s0, s1, i)]
        if not vis: cur = None; continue
        if cur not in vis:
            first = next((face.get(int(v[t])) for t in range(s0, s1) if face.get(int(v[t])) in vis), None)
            cur, last = (first if first is not None else max(vis, key=lambda i: len(a["tracks"][i]))), s0
        for t in range(s0, s1):
            want = face.get(int(v[t]))
            if want is not None and want != cur and want in vis and t - last >= mins:
                cur, last = want, t
            out[t] = cur
    return out, face

LIP_WIN = 1.0       # seconds of lip scores averaged when choosing
LIP_SURE = 1.5      # a face must talk this many times more than the shown face before the camera moves to it

def _stretches(vf, n, blip):
    """Stable voice stretches [(f0, f1, voice)]; a different voice shorter than blip frames is merged away."""
    v = vf.copy() if vf is not None else np.zeros(n, int); k = 0
    while k < n:
        e = k
        while e < n and v[e] == v[k]: e += 1
        if e - k < blip and k > 0: v[k:e] = v[k - 1]
        k = e
    out, k = [], 0
    while k < n:
        e = k
        while e < n and v[e] == v[k]: e += 1
        out.append((k, e, int(v[k]))); k = e
    return out

def decide_lips(a, tk, vf=None):
    """Active speaker per frame from real lip reading (tk = lips.talk scores) and, when known, voice turns.
    The camera only goes to a face whose lips are clearly moving with the speech; voice changes mark where a cut may
    happen, so a face that moves while someone else talks (drinking, lip biting, a hand on the mouth) is never chosen."""
    ids, n = a["ids"], a["n"]; out = np.full(n, -1)
    if not ids or n == 0: return out
    k = max(2, int(LIP_WIN * FPS))
    sm = {i: np.convolve(np.nan_to_num(tk[i], nan=0.0), np.ones(k) / k, mode="same") for i in ids}
    # who each voice is: the face that talks most, summed over every frame of that voice in the clip
    face = {}
    if vf is not None:
        for v in sorted(set(vf.tolist()) - {-1}):
            on = vf == v
            if on.sum() >= 3:
                tot = {i: float(sm[i][on].mean()) for i in ids}
                best = max(tot, key=tot.get); rest = sorted(tot.values())[-2] if len(tot) > 1 else 0.0
                if tot[best] > 0 and tot[best] >= 1.2 * rest: face[v] = best
    mins = int(VOICE_MIN_SHOT * FPS); blip = int(VOICE_BLIP * FPS)
    cur, last = None, -999
    for s0, s1 in _shots(a):
        vis = [i for i in ids if _visible(a, s0, s1, i)]
        if not vis: cur = None; continue
        if cur not in vis:
            hz = min(s1, s0 + int(2 * FPS))
            cur, last = max(vis, key=lambda i: float(sm[i][s0:hz].mean())), s0
        if vf is not None: parts = _stretches(vf[s0:s1], s1 - s0, blip)
        else:                                   # no voice turns: judge the lips in 1.5 s blocks
            b = max(1, int(1.5 * FPS)); parts = [(k, min(s1 - s0, k + b), -1) for k in range(0, s1 - s0, b)]
        for f0, f1, v in parts:
            f0 += s0; f1 += s0
            seg = {i: float(sm[i][f0:f1].mean()) for i in vis}
            top = max(seg, key=seg.get)
            want = face.get(v) if v >= 0 else None
            if want not in vis or seg[want] < 0.5 * seg[top]: want = top      # the voice's face is not talking here: trust the lips
            if (want != cur and f0 - last >= mins and seg[want] > LIP_SURE * max(seg.get(cur, 0.0), 1e-6) and seg[want] > 0.15):
                cur, last = want, f0
            out[f0:f1] = cur
    return out

def segments(a, who):
    """-> list of dict(t0, t1, id, box). box = median face box of that person in the segment (None = no face)."""
    n = a["n"]
    if n == 0:
        return []
    bounds = {s0 for s0, _ in _shots(a)}
    segs, s = [], 0
    for t in range(1, n + 1):
        if t == n or who[t] != who[s] or t in bounds:
            segs.append((s, t, int(who[s])))
            s = t
    out = []
    for s, t, i in segs:
        fr = [b for f, b in a["tracks"].get(i, {}).items() if s <= f < t] if i >= 0 else []
        box = tuple(float(np.median([b[k] for b in fr])) for k in range(4)) if fr else None
        out.append({"t0": s / FPS, "t1": t / FPS, "id": i, "box": box})
    if out:
        out[0]["t0"] = 0.0
    return out


MICRO_SHOT = 0.5      # shots shorter than this keep the previous crop (a flash, a dissolve, a cut-detector blip)
BUSY_MEDIAN = 2.5     # median shot below this = a busy multi-camera edit: one zoom level for the whole clip

def steady(segs, fw, fh, log=None):
    """Hysteresis across shots, so a multi-camera show that cuts every second does not also jump in zoom every second.
    The source's own cuts stay (they are in the footage); what we add on top is kept calm:
    - a very short shot keeps the crop of the shot before it instead of flashing a new framing for a moment
    - in a busy edit every shot uses the same crop size; only the position follows the person talking"""
    if len(segs) < 2: return segs
    out = [dict(segs[0])]
    for s in segs[1:]:
        if s["t1"] - s["t0"] < MICRO_SHOT: out[-1]["t1"] = s["t1"]; continue        # keep the previous framing
        out.append(dict(s))
    if out[0]["t1"] - out[0]["t0"] < MICRO_SHOT and len(out) > 1:                    # a blip at the very start
        out[1]["t0"] = out[0]["t0"]; out.pop(0)
    lens = sorted(s["t1"] - s["t0"] for s in out)
    if len(out) >= 3 and lens[len(lens) // 2] < BUSY_MEDIAN:
        faced = [(s["crop"][3], s["t1"] - s["t0"]) for s in out if s.get("box")]
        if faced:
            faced.sort(); half, acc, ch = sum(w for _, w in faced) / 2, 0.0, faced[-1][0]
            for h, w in faced:                                                         # time-weighted median crop height
                acc += w
                if acc >= half: ch = h; break
            ch = int(min(fh, ch)) // 2 * 2; cw = int(ch * 9 / 16) // 2 * 2
            for s in out:
                if s.get("box"):
                    x, y, w, h = s["box"]; cx, cy = x + w / 2, y + h / 2 + ch * 0.12
                else: cx, cy = fw / 2, fh / 2
                s["crop"] = (int(np.clip(cx - cw / 2, 0, fw - cw)) // 2 * 2, int(np.clip(cy - ch / 2, 0, fh - ch)) // 2 * 2, cw, ch)
            log and log(f"Busy multi-camera edit: one framing size for all {len(out)} shots")
    return out

def crop_for(box, fw, fh, aspect=9 / 16, min_frac=0.5):
    """Still crop (x, y, w, h ints) around a face: tight but never below min_frac of the frame height."""
    x, y, w, h = box
    ch = float(np.clip(h * 4.2, fh * min_frac, fh))
    cw = ch * aspect
    if cw < w * 2.2:               # very wide face box: make room
        cw = w * 2.2
        ch = cw / aspect
    ch = min(ch, fh); cw = ch * aspect
    cx = x + w / 2
    cy = y + h / 2 + ch * 0.12     # face in the upper third, a bit of shoulders below
    x0 = float(np.clip(cx - cw / 2, 0, fw - cw))
    y0 = float(np.clip(cy - ch / 2, 0, fh - ch))
    return int(x0) // 2 * 2, int(y0) // 2 * 2, int(cw) // 2 * 2, int(ch) // 2 * 2


def plan(video, start, end, fw, fh, words, prog=None, log=None, duration=None):
    a = analyse(video, start, end, fw, fh, words, prog)
    who, how, vf = None, "movement", None
    if len(a["ids"]) > 1:
        try:
            from . import voice
            turns = voice.diarize(video, start, end, words, log=log, duration=duration)
            if turns: vf = voice.frames(turns, a["n"], FPS)
        except Exception as e:
            log and log(f"Voice turns skipped ({type(e).__name__}: {e})")
        try:                                   # 1st choice: the audio-visual speaker model (watches and listens)
            from . import asd
            if os.environ.get("CLIPSURGE_NO_ASD") != "1" and asd.ensure(log):
                tk = asd.talk(video, start, end, fw, fh, a, FPS, prog=(lambda f: prog and prog(min(1.0, 0.7 + 0.3 * f))))
                who = decide_lips(a, tk, vf); how = "speaker model" + ("+voice" if vf is not None else ""); a["talk"] = tk
        except Exception as e:
            who = None; log and log(f"Speaker model skipped ({type(e).__name__}: {e})")
        try:
            from . import lips
            if who is not None: pass
            elif lips.available() and lips.ensure(log):
                frames, rate = lips.measure(video, start, end, fw, fh, prog=(lambda f: prog and prog(min(1.0, 0.7 + 0.3 * f))))
                tk = lips.talk(a, frames, rate, lips.envelope(video, start, end, len(frames), rate), FPS)
                who = decide_lips(a, tk, vf); how = "lips" + ("+voice" if vf is not None else "")
                a["talk"] = tk
            elif not lips.available():
                log and log("Lip reading not installed (mediapipe); cut-to-speaker uses voice and movement")
        except Exception as e:
            who = None; log and log(f"Lip reading skipped ({type(e).__name__}: {e})")
        if who is None and vf is not None:
            who, face = decide_voice(a, vf)
            if who is not None: how = "voice"
    if who is None: who = decide(a)
    log and log(f"Speaker chosen by {how}")
    a["how"] = how
    segs = segments(a, who)
    for s in segs:
        if s["box"]:
            s["crop"] = crop_for(s["box"], fw, fh)
        else:                   # nobody found in this shot: centred vertical slice
            cw = int(fh * 9 / 16) // 2 * 2
            s["crop"] = ((fw - cw) // 2 // 2 * 2, 0, cw, fh // 2 * 2)
    segs = steady(segs, fw, fh, log)
    people = max([sum(1 for i in a["ids"] if _visible(a, s0, s1, i)) for s0, s1 in _shots(a)] + [0])
    return {"people": people, "segments": segs, "analysis": a, "who": who}
