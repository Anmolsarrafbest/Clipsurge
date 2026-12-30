"""Phase 2 unit tests for longform_condenser, scene-break splitting, watchability gate,
independent Shorts extraction on HOLD, and VFR-safe mastered rendering (zero live API/deletions)."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from GameplayAutomation.tools import episode_splitter as es
from GameplayAutomation.tools import longform_condenser as lc
import run_gameplay as app


# ---------------------------------------------------------------------------
# 1. keep_segments()
# ---------------------------------------------------------------------------
def test_keep_segments_strips_menus_and_travel_keeps_excited_and_story_speech():
    n = 120
    action = np.zeros(n, dtype=np.float32)
    mic = np.zeros(n, dtype=bool)
    excited = np.zeros(n, dtype=bool)
    story = np.zeros(n, dtype=bool)
    dead = np.zeros(n, dtype=bool)

    # Active gunfight 10..20s
    action[10:20] = 0.8
    # Long silent travel gap 20..45s (25s >= 8s) -> stripped
    # Dead menu/loading screen 45..60s -> stripped
    dead[45:60] = True
    action[45:60] = 0.6  # normal action flag on dead frame without excited -> still stripped
    # Dead/downed screen 60..70s with excited screaming at 64..66s -> kept!
    dead[60:70] = True
    mic[64:66] = True
    excited[64:66] = True
    # Stream-0 NPC/friend dialogue 90..100s
    story[90:100] = True

    # Story game (Far Cry 5): Stream-0 speech MUST be kept.
    assert lc.is_story_game("Far Cry 5") is True
    assert lc.is_story_game("A Way Out") is True
    assert lc.is_story_game("Delta Force") is False

    segs_story = lc.keep_segments(
        action, mic, excited, story, dead,
        story_game=True, action_threshold=0.5, min_skip_gap=8, min_keep_span=4, pad=2,
    )
    # Expect 3 separate kept regions: ~8..22, ~62..68, ~88..102
    assert len(segs_story) == 3
    assert segs_story[0] == (8.0, 22.0)
    assert segs_story[1] == (62.0, 68.0)
    assert segs_story[2] == (88.0, 102.0)
    # Verify dead non-excited menu (45..60) was stripped completely
    assert not any(a < 58.0 and b > 47.0 for a, b in segs_story)

    # Non-story game (Delta Force): Stream-0 speech MUST be ignored.
    segs_arena = lc.keep_segments(
        action, mic, excited, story, dead,
        story_game=False, action_threshold=0.5, min_skip_gap=8, min_keep_span=4, pad=2,
    )
    assert len(segs_arena) == 2
    assert segs_arena[0] == (8.0, 22.0)
    assert segs_arena[1] == (62.0, 68.0)

    # Short pause (< 8s) must merge, and word bounds must prevent mid-word cuts.
    a2 = np.zeros(40, dtype=np.float32)
    a2[5:10] = 0.9
    a2[18:22] = 0.9  # padded: [3,12] and [16,24] gap=4s < 8s -> merged to [3,24]
    words = [(0, 2.2, 3.6, "arre"), (1, 23.4, 24.9, "bhai")]
    merged = lc.keep_segments(a2, np.zeros(40, bool), pad=2, min_skip_gap=8, min_keep_span=4, word_bounds=words)
    assert merged == [(2.2, 24.9)]


def test_dead_mask_from_runs_ignores_downed_by_default():
    runs = [
        {"kind": "black", "start": 2.0, "end": 5.0},
        {"kind": "static", "start": 10.0, "end": 14.0},
        {"kind": "downed", "start": 20.0, "end": 25.0},
    ]
    mask = lc.dead_mask_from_runs(runs, 30)
    assert mask[2:5].all() and mask[10:14].all()
    assert not mask[20:25].any()


# ---------------------------------------------------------------------------
# 2. evaluate_watchability()
# ---------------------------------------------------------------------------
def test_evaluate_watchability_publish_and_hold_rules():
    # 22-minute action-packed non-story session with 4 hot moments (~1.82/10m) -> PUBLISH
    segs_22 = [(0.0, 1320.0)]
    cands_hot = [{"peak_sec": t, "local_score": 1.5} for t in (120, 420, 800, 1100)]
    v_pub = lc.evaluate_watchability(segs_22, raw_seconds=2400.0, candidates=cands_hot, story_game=False)
    assert v_pub["decision"] == "PUBLISH"
    assert v_pub["minutes"] == 22.0
    assert v_pub["cut_pct"] == 45.0
    assert v_pub["hot_moments"] == 4
    assert v_pub["moments_per_10min"] >= 1.0

    # 7-minute session -> HOLD even with high density and story_game=True
    v_short = lc.evaluate_watchability([(0.0, 420.0)], raw_seconds=1800.0, candidates=cands_hot, story_game=True)
    assert v_short["decision"] == "HOLD"
    assert "7.0 min" in v_short["reason"]

    # 20-minute non-story session with 1 hot moment (0.5/10m < 1.0) -> HOLD
    v_low = lc.evaluate_watchability(
        [(0.0, 1200.0)], raw_seconds=2400.0,
        candidates=[{"peak_sec": 300.0, "local_score": 1.4}],
        story_game=False,
    )
    assert v_low["decision"] == "HOLD"
    assert v_low["moments_per_10min"] == 0.5

    # Story game >= 12 min with low moment density -> still PUBLISH!
    v_story = lc.evaluate_watchability(
        [(0.0, 900.0)], raw_seconds=1800.0, candidates=[], story_game=True,
    )
    assert v_story["decision"] == "PUBLISH"
    assert v_story["story_game"] is True

    # Triage scores (>= 6) take priority over local_score when present!
    v_tri_hold = lc.evaluate_watchability(
        [(0.0, 1200.0)], raw_seconds=2400.0,
        candidates=[
            {"id": "C00", "peak_sec": 200.0, "local_score": 1.9, "triage_score": 4},
            {"id": "C01", "peak_sec": 600.0, "local_score": 1.9, "triage_score": 5},
        ],
        story_game=False,
    )
    assert v_tri_hold["decision"] == "HOLD"
    assert v_tri_hold["hot_source"] == "triage"
    assert v_tri_hold["hot_moments"] == 0

    v_tri_pub = lc.evaluate_watchability(
        [(0.0, 1200.0)], raw_seconds=2400.0,
        candidates=[
            {"id": "C00", "peak_sec": 200.0, "local_score": 1.2, "triage_score": 6},
            {"id": "C01", "peak_sec": 600.0, "local_score": 1.2, "triage_score": 7},
        ],
        story_game=False,
    )
    assert v_tri_pub["decision"] == "PUBLISH"
    assert v_tri_pub["hot_moments"] == 2


# ---------------------------------------------------------------------------
# 3. split_episodes()
# ---------------------------------------------------------------------------
def test_split_episodes_picks_largest_gap_and_handles_nogap_block():
    # 42-minute condensed video (2520s) with small gaps (15s, 20s) and ONE large gap (180s) at 21 min (1260s).
    segs = [
        (0.0, 600.0),          # cum 600s
        (615.0, 1020.0),       # cum 1005s (gap 15s)
        (1040.0, 1260.0),      # cum 1225s (gap 20s)
        (1440.0, 1660.0),      # cum 1445s (gap 180s <-- largest inside [900, 1800]!)
        (1685.0, 2760.0),      # cum 2520s (gap 25s)
    ]
    eps = lc.split_episodes(segs, min_sec=900, max_sec=1800)
    assert len(eps) == 2
    ep1_dur = sum(b - a for a, b in eps[0])
    ep2_dur = sum(b - a for a, b in eps[1])
    assert 900 <= ep1_dur <= 1800
    assert 900 <= ep2_dur <= 1800
    assert eps[0][-1][1] == 1260.0
    assert eps[1][0][0] == 1440.0

    # Continuous 38-minute (2280s) no-gap action block with a quiet non-speech dip at 1680s.
    energy = np.ones(2300, dtype=np.float32) * 0.8
    energy[1680] = 0.02
    speech = np.ones(2300, dtype=bool)
    speech[1680] = False
    nogap_eps = lc.split_episodes(
        [(0.0, 2280.0)], min_sec=900, max_sec=1800,
        energy=energy, speech=speech,
    )
    assert len(nogap_eps) == 2
    assert nogap_eps[0][-1][1] == nogap_eps[1][0][0] <= 1380.0
    assert all(900 <= sum(b - a for a, b in ep) <= 1800 for ep in nogap_eps)

    # Tail < 6 min attached when total <= 35 min (1500s + 300s = 1800s <= 2100s)
    short_tail = lc.split_episodes([(0.0, 1500.0), (1600.0, 1900.0)], min_sec=900, max_sec=1800)
    assert len(short_tail) == 1
    assert sum(b - a for a, b in short_tail[0]) == 1800.0


# ---------------------------------------------------------------------------
# 4. HOLD long-form verdict does NOT block Phase 1 Shorts extraction
# ---------------------------------------------------------------------------
def test_longform_hold_does_not_block_shorts_extraction(tmp_path, monkeypatch):
    in_root = tmp_path / "GamingVideos"
    out_root = tmp_path / "exports"
    state_dir = tmp_path / "state"
    (in_root / "Far Cry 5").mkdir(parents=True)
    out_root.mkdir()
    state_dir.mkdir()
    src = in_root / "Far Cry 5" / "slow_session.mp4"
    src.write_bytes(b"synthetic-coop-video" * 100)
    fp = app.file_fingerprint(src)

    # Pre-mark recording as HOLD for long-form in state ledger.
    db = state_dir / app.LEDGER_FILENAME
    app.save_state(db, {
        str(src.resolve()).casefold(): {
            "source_path": str(src.resolve()),
            "fingerprint": fp,
            "game": "Far Cry 5",
            "longform_status": "HOLD",
            "held_since": "2026-12-25T00:00:00+00:00",
        }
    })

    staged_calls = []

    def fake_stage(video, game, tracks, directory, **kwargs):
        staged_calls.append((Path(video), game))
        Path(directory).mkdir(parents=True, exist_ok=True)
        (Path(directory) / "candidates.json").write_text(json.dumps({
            "game": game, "source": str(video), "shadowplay_2track": True, "candidates": [],
        }), encoding="utf-8")

    monkeypatch.setenv("HEAD_SHORTS_EDITOR_LLM", "false")
    monkeypatch.setattr(app, "read_channel_uploads", lambda: {})
    from contextlib import nullcontext
    monkeypatch.setattr(app, "media_worker", lambda *a, **k: nullcontext())
    with patch("coop_candidates.detect_shadowplay_tracks", return_value=({"me": 1}, {"classification": "ok"})), \
         patch("coop_candidates.stage", side_effect=fake_stage):
        rc = app.run_nightly(in_root, out_root, state_dir, 0, False, only_video=src)

    assert rc == 0
    assert len(staged_calls) == 1
    assert staged_calls[0][0] == src.resolve()


def test_produce_condensed_records_hold_and_logs_message(tmp_path, monkeypatch, capsys):
    src = tmp_path / "Delta Force" / "boring.mp4"
    src.parent.mkdir()
    src.write_bytes(b"fake-video")
    monkeypatch.setattr(es, "_probe", lambda p: (2400.0, 1))
    state = {}
    sf = tmp_path / "processed.sqlite"
    sigs = {
        "story_game": False,
        "action": np.zeros(2400, dtype=np.float32),
        "mic_speech": np.zeros(2400, dtype=bool),
        "story_speech": np.zeros(2400, dtype=bool),
        "excited": np.zeros(2400, dtype=bool),
        "dead": np.zeros(2400, dtype=bool),
        "energy": np.zeros(2400, dtype=np.float32),
        "candidates": [],
    }
    manifest, rows = es.produce_condensed(
        src, "Delta Force", tmp_path / "out", {}, state=state, state_file=sf, signals=sigs,
    )
    assert manifest is None and rows == []
    out = capsys.readouterr().out
    assert "[longform] HOLD boring.mp4" in out
    assert ("raw kept until manually deleted or promoted" in out) or ("raw kept for" in out)
    rec = next(iter(state.values()))
    assert rec["longform_status"] == "HOLD"
    assert rec["held_since"]
    assert rec["longform_watchability"]["decision"] == "HOLD"


def test_produce_condensed_scans_profanity_on_condensed_track1_pcm(tmp_path, monkeypatch):
    src = tmp_path / "Far Cry 5" / "good.mp4"
    src.parent.mkdir()
    src.write_bytes(b"fake-video")
    monkeypatch.setattr(es, "_probe", lambda p: (2400.0, 2))
    monkeypatch.setattr(es, "require_space", lambda *a, **k: None)
    monkeypatch.setattr(es, "title_edits", lambda *a, **k: None)
    sigs = {
        "story_game": True,
        "action": np.ones(1200, dtype=np.float32) * 0.9,
        "mic_speech": np.zeros(1200, dtype=bool),
        "story_speech": np.zeros(1200, dtype=bool),
        "excited": np.zeros(1200, dtype=bool),
        "dead": np.zeros(1200, dtype=bool),
        "energy": np.ones(1200, dtype=np.float32) * 0.5,
        "candidates": [{"peak_sec": 100.0, "local_score": 1.8}],
    }
    captured = {}

    def fake_render(source, segs, dest, **kwargs):
        captured["has_scanner"] = callable(kwargs.get("profanity_scanner"))
        return {"sha256": "abc123", "duration_sec": 1200.0, "encoder": "libx264", "mic_gain_db": 0.0, "beeps": 2, "two_pass_loudnorm": False}

    with patch.object(es, "scan_profanity", side_effect=AssertionError("must NOT scan raw dead-gap range")), \
         patch.object(es.longform_condenser, "render_condensed_episode", side_effect=fake_render):
        manifest, rows = es.produce_condensed(src, "Far Cry 5", tmp_path / "out", {}, signals=sigs)

    assert manifest is not None and len(rows) == 1
    assert captured["has_scanner"] is True
    assert rows[0]["beeps"] == 2


# ---------------------------------------------------------------------------
# 6. render_condensed_episode() VFR-safe + PCM + Stage-0/1 -14 LUFS commands
# ---------------------------------------------------------------------------
def test_render_condensed_episode_commands_and_nvenc_fallback(tmp_path):
    src = tmp_path / "source.mp4"
    src.write_bytes(b"raw")
    dest = tmp_path / "ep01.mp4"
    issued = []
    fail_first = {"done": False}

    def fake_runner(cmd):
        issued.append(cmd)
        if "h264_nvenc" in cmd and not fail_first["done"]:
            fail_first["done"] = True
            raise RuntimeError("NVENC unavailable")
        # Create dummy intermediate files so early unlink cleanup is actually exercised.
        out_p = Path(cmd[-1])
        if out_p.suffix in {".mkv", ".wav", ".mp4"}:
            out_p.write_bytes(b"dummy")

    res = lc.render_condensed_episode(
        src, [(10.0, 40.0), (100.0, 145.0)], dest,
        audio_count=2, encoder="h264_nvenc", mic_gain_db=8.5,
        profanity_scanner=lambda wav: [(3.0, 3.5)],
        loudnorm_measurer=lambda _mkv: {"input_i": "-inf"},  # triggers single-pass fallback!
        runner=fake_runner, verifier=lambda p, d: "deadbeef",
        tmp_parent=tmp_path,
    )
    assert res["encoder"] == "libx264"
    assert res["duration_sec"] == 75.0
    assert res["sha256"] == "deadbeef"
    assert res["mic_gain_db"] == 8.5
    assert res["beeps"] == 1
    assert res["two_pass_loudnorm"] is False
    assert "seg_0000.mkv" in res["unlinked_early"]
    assert "seg_0001.mkv" in res["unlinked_early"]
    assert "condensed_track1.wav" in res["unlinked_early"]
    assert "mastered.wav" in res["unlinked_early"]
    assert "stitched.mkv" in res["unlinked_early"]
    assert dest.is_file()

    seg_cmds = [c for c in issued if any(str(x).endswith(".mkv") for x in c) and "-filter_complex" in c and "concat" not in c and "loudnorm" not in " ".join(c)]
    assert any("libx264" in c for c in seg_cmds)
    for c in seg_cmds:
        joined = " ".join(c)
        assert "fps=60,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=2,trim=end_frame=" in joined
        assert "aresample=48000:async=1:first_pts=0,apad,atrim=end_sample=" in joined
        assert "afade=t=in:d=0.05" in joined
        assert "pcm_s16le" in c
        assert "[a0]" in joined and "[a1]" in joined

    concat_cmds = [c for c in issued if "concat" in c]
    assert len(concat_cmds) == 1
    assert "-c:v" in concat_cmds[0] and "copy" in concat_cmds[0]

    master_cmds = [c for c in issued if "loudnorm=I=-14:TP=-1.0:LRA=11" in " ".join(c)]
    assert len(master_cmds) == 1
    m_joined = " ".join(master_cmds[0])
    assert "volume=8.5dB," in m_joined
    assert "highpass=f=120" in m_joined  # Stage-1 VOCAL_FILTER reused
    assert "between(t,3.000,3.500)" in m_joined
    assert "linear=true" not in m_joined  # -inf stats fell back cleanly to single-pass
    assert "alimiter=limit=0.95:level=0[aout]" in m_joined

    mux_cmds = [c for c in issued if "aac" in c and "192k" in c]
    assert len(mux_cmds) == 1
    assert "-movflags" in mux_cmds[0] and "+faststart" in mux_cmds[0]
