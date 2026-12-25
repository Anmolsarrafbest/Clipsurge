"""Plan source-time intervals once for picture, sound, mutes and captions."""
from math import ceil


def compress(start, end, speech, impacts=()):
    """Preserve both speakers and impact intervals. Keep 133 ms of longer pauses."""
    if start < 0 or end <= start:
        raise ValueError("Invalid edit interval")
    occupied = sorted((max(start,a),min(end,b)) for a,b,*_ in [*speech,*impacts]
                      if a < end and b > start and b > a)
    if not occupied:
        raise ValueError("No verified dialogue or action")
    cuts = []
    left, previous = start, None
    for a,b in occupied:
        if previous is not None and a-previous > .350001:
            cuts.append((left,previous+4/60))
            left = a-4/60
        previous = max(previous or start,b)
    return cuts+[(left,end)]


def pace(cuts):
    # Split at zoom changes. Round boundaries, not individual audio lengths.
    result = []
    for a,b,*extra in cuts:
        n = max(1,ceil((b-a)/5.5))
        bounds = [round(60*(a+(b-a)*i/n))/60 for i in range(n+1)]
        result.extend((x,y,*extra) for x,y in zip(bounds,bounds[1:]) if y>x)
    return result


def solo_window(duration, peak, action):
    # Activity sampled every half second. Start on the first sustained motion
    # near the event, keeping the payoff inside the final second.
    end = min(duration,peak+.8)
    candidates = [i/2 for i in range(max(0,ceil((end-15)*2)),int((end-9)*2)+1)
                  if i<len(action) and action[i] > .15]
    trigger = candidates[0] if candidates else max(0,peak-11)
    start = max(0,trigger-1)
    if end-start < 10:
        return None
    return start,end-start


def visual_impacts(path,start,end):
    """Protect short flashes or abrupt motion bursts in source-time dialogue gaps."""
    import cv2
    import numpy as np
    import subprocess
    raw = subprocess.check_output(["ffmpeg","-v","error","-threads","2","-ss",str(start),
        "-t",str(end-start),"-i",str(path),"-an","-vf","fps=10,scale=96:54",
        "-pix_fmt","gray","-f","rawvideo","-"])
    frames = np.frombuffer(raw,np.uint8).reshape(-1,54,96).astype(np.float32)
    if len(frames)<2:
        return []
    delta = np.abs(np.diff(frames,axis=0)).mean(axis=(1,2))
    flash = np.abs(np.diff(frames.mean(axis=(1,2))))
    spikes = (delta>max(26,float(np.median(delta))*2.7)) | (flash>25)
    return [(start+i/10-.15,start+i/10+.45) for i in np.flatnonzero(spikes)]
