"""Cold opens require an explicit, per-clip editorial cue. No transition media."""


def opening(cue, punchline, *, enabled=False):
    if not enabled:
        return []
    if cue is None or punchline is None or cue < 0 or punchline-cue < 1.55:
        raise ValueError("Need a cliffhanger before the punchline")
    return [(cue, min(cue+2, punchline-.05))]
