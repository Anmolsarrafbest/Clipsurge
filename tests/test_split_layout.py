import numpy as np

from GameplayAutomation.tools import split_layout as sl


def _make_horizontal_split(bg=32, seam=0, noise_seed=0):
    rng = np.random.default_rng(noise_seed)
    frame = np.full((180, 320), bg, dtype=np.float32)
    frame[:88, :] += rng.normal(0, 2.0, size=(88, 320))
    frame[92:, :] += rng.normal(0, 2.0, size=(88, 320)) + 14.0
    frame[88:92, :] = seam
    return np.clip(frame, 0, 255).astype(np.uint8)


def _make_vertical_split(bg=90, seam=0, noise_seed=1):
    rng = np.random.default_rng(noise_seed)
    frame = np.full((180, 320), bg, dtype=np.float32)
    frame[:, :158] += rng.normal(0, 2.0, size=(180, 158))
    frame[:, 162:] += rng.normal(0, 2.0, size=(180, 158)) + 25.0
    frame[:, 158:162] = seam
    return np.clip(frame, 0, 255).astype(np.uint8)


def _make_ambiguous_frame():
    rng = np.random.default_rng(7)
    return np.clip(100 + rng.normal(0, 15, size=(180, 320)), 0, 255).astype(np.uint8)


def _make_partial_seam_frame():
    # Sharp jump across only 3 of 8 chunks (37.5% < 75%) -> MUST stay fullscreen!
    rng = np.random.default_rng(9)
    frame = np.full((180, 320), 60, dtype=np.float32) + rng.normal(0, 2.0, size=(180, 320))
    frame[90:, :120] += 40.0
    return np.clip(frame, 0, 255).astype(np.uint8)


def test_dark_low_contrast_horizontal_split_not_vertical():
    frame = _make_horizontal_split(bg=28, seam=0)
    res = sl.score_frame_layout(frame)
    assert res["layout"] == sl.LAYOUT_HORIZONTAL
    assert res["r_h"] > 1.5 * res["r_v"]
    assert res["coord"] is not None


def test_vertical_split_and_ambiguous_fullscreen_fallback():
    v_res = sl.score_frame_layout(_make_vertical_split())
    assert v_res["layout"] == sl.LAYOUT_VERTICAL
    assert v_res["r_v"] > 1.5 * v_res["r_h"]

    amb_res = sl.score_frame_layout(_make_ambiguous_frame())
    assert amb_res["layout"] == sl.LAYOUT_FULLSCREEN

    partial_res = sl.score_frame_layout(_make_partial_seam_frame())
    assert partial_res["layout"] == sl.LAYOUT_FULLSCREEN


def test_mid_clip_transition_and_hysteresis():
    samples = []
    for i in range(6):
        samples.append((i * 0.5, sl.LAYOUT_VERTICAL if i == 2 else sl.LAYOUT_FULLSCREEN))
    for i in range(6, 16):
        samples.append((i * 0.5, sl.LAYOUT_FULLSCREEN if i == 10 else sl.LAYOUT_HORIZONTAL))
    for i in range(16, 24):
        samples.append((i * 0.5, sl.LAYOUT_VERTICAL))

    segs = sl.smooth_timeline(samples, step_sec=0.5, median_window=5, min_run_sec=1.5, end_sec=12.0)
    assert [s["layout"] for s in segs] == [
        sl.LAYOUT_FULLSCREEN,
        sl.LAYOUT_HORIZONTAL,
        sl.LAYOUT_VERTICAL,
    ]
    assert segs[0]["start"] == 0.0
    assert segs[-1]["end"] == 12.0


def test_stationary_seam_rejects_moving_horizon():
    moving = [
        (0.0, sl.LAYOUT_HORIZONTAL, 86),
        (0.5, sl.LAYOUT_HORIZONTAL, 90),  # jumped 4px (> 2px)
        (1.0, sl.LAYOUT_HORIZONTAL, 94),  # jumped 4px (> 2px)
    ]
    assert [lbl for _, lbl in sl.filter_stationary_seams(moving)] == [
        sl.LAYOUT_FULLSCREEN, sl.LAYOUT_FULLSCREEN, sl.LAYOUT_FULLSCREEN,
    ]

    steady = [
        (0.0, sl.LAYOUT_HORIZONTAL, 90),
        (0.5, sl.LAYOUT_HORIZONTAL, 91),  # drift 1px (<= 2px)
        (1.0, sl.LAYOUT_HORIZONTAL, 90),
    ]
    assert [lbl for _, lbl in sl.filter_stationary_seams(steady)] == [
        sl.LAYOUT_HORIZONTAL, sl.LAYOUT_HORIZONTAL, sl.LAYOUT_HORIZONTAL,
    ]
