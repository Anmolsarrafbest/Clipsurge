import numpy as np

from GameplayAutomation.tools import longform_matches as lm


def test_detects_dark_and_static_loading_screens_and_keeps_gameplay():
    # Build 20 frames at 2s step = 40s:
    # 0..4 (0-10s): active changing gameplay
    # 5..10 (10-22s): dark loading screen (6 frames = 12s >= 6s)
    # 11..19 (22-40s): active changing gameplay
    rng = np.random.default_rng(7)
    frames = np.empty((20, 36, 64), dtype=np.uint8)
    for i in range(20):
        if 5 <= i <= 10:
            frames[i] = 4  # near-black loading screen
        else:
            frames[i] = rng.integers(30, 230, size=(36, 64), dtype=np.uint8)

    flags = lm.classify_loading_frames(frames)
    spans = lm.spans_from_flags(flags, 0.0, 40.0, sample_step=2.0, min_loading_sec=6.0)
    assert len(spans) == 1
    assert 8.0 <= spans[0][0] <= 11.0
    assert 20.0 <= spans[0][1] <= 23.0

    segs = lm.gameplay_segments(0.0, 120.0, [(30.0, 45.0)], min_segment_sec=15.0)
    assert segs == [(0.0, 30.0), (45.0, 120.0)]


def test_static_lobby_frame_flagged_brief_flash_ignored():
    frames = np.empty((10, 24, 32), dtype=np.uint8)
    rng = np.random.default_rng(1)
    for i in range(10):
        frames[i] = rng.integers(40, 220, size=(24, 32), dtype=np.uint8)
    # Only 2 identical frames (2s diff < min_loading_sec=6s) -> NOT cut
    frames[4] = 120
    frames[5] = 120
    flags = lm.classify_loading_frames(frames)
    assert flags[5] is True
    assert lm.spans_from_flags(flags, 0.0, 20.0, sample_step=2.0, min_loading_sec=6.0) == []


def test_build_match_transition_filtergraph_xfade_title_and_beeps():
    segs = [(0.0, 120.0), (140.0, 260.0)]
    fc, dur = lm.build_match_transition_filtergraph(
        segs, 0.0, 2, beep_spans=[(10.0, 10.5), (150.0, 151.0)],
        match_titles=["Match 1", "Match 2: Next Lobby"],
        transition="fadeblack", transition_sec=0.75, title_sec=2.5,
    )
    assert dur == 239.25
    assert "xfade=transition=fadeblack:duration=0.750:offset=119.250" in fc
    assert "acrossfade=d=0.750" in fc
    assert "drawtext=text='Match 2\\: Next Lobby'" in fc
    # Beep inside Match 2 at raw 150.0s must remap to 119.25 + (150 - 140) = 129.25s!
    assert "between(t,129.250,130.250)" in fc
    assert "sine=frequency=1000" in fc


def test_delta_force_clipped_spans_produce_loading_gaps_and_match_titles():
    # Simulated Delta Force OCR gameplay spans inside a 0..1200s episode
    gp_spans = [(0.0, 500.0), (545.0, 1100.0)]
    loading = [(gp_spans[i][1], gp_spans[i + 1][0]) for i in range(len(gp_spans) - 1)]
    assert loading == [(500.0, 545.0)]
    fc, dur = lm.build_match_transition_filtergraph(gp_spans, 0.0, 2, transition="fadeblack", transition_sec=0.75)
    assert round(dur, 2) == 1054.25
    assert "xfade=transition=fadeblack" in fc
    assert "Match 2" in fc
