from pathlib import Path
from unittest.mock import MagicMock, patch
import numpy as np
import pytest

from GameplayAutomation.tools import clipsurge_edit as ce
from GameplayAutomation.tools import head_shorts_editor as editor
from GameplayAutomation.tools import hinglish_captions


def test_preromanized_words_survive_fixes_replace_and_delete_and_ascii_ass(tmp_path):
    # Pre-Romanize raw Whisper tokens containing Devanagari + Urdu + English mishearing
    raw = [
        (0, 10.1, 10.5, "भाई"),
        (1, 10.6, 11.1, "halikoshtar"),
        (2, 11.2, 11.6, "دیکھو"),
        (3, 11.7, 12.1, "umm_junk"),
    ]
    pre = ce.romanize_words(raw)
    assert [w[3] for w in pre] == ["bhai", "halikoshtar", "dekho", "umm_junk"]

    # Also test non-ASCII word directly entering rebase_captions without fixes -> transliterated, never dropped!
    extra = pre + [(4, 12.2, 12.7, "یار")]
    segs = [(10.0, 14.0)]
    fixes = [{"i": 1, "t": "helicopter"}, {"i": 3, "t": ""}]
    rebased = ce.rebase_captions(extra, segs, fixes=fixes)
    assert [w["text"] for w in rebased] == ["bhai", "helicopter", "dekho", "yaar"]
    assert all(w["text"].isascii() for w in rebased)

    chunks = ce.chunk_captions(rebased)
    ass = tmp_path / "words.ass"
    hinglish_captions.subtitles(ass, "Chopper crash ho gaya", chunks, 4.0)
    txt = ass.read_text(encoding="utf-8")
    assert txt.isascii()
    assert "helicopter" in txt
    assert "umm_junk" not in txt
    assert "yaar" in txt


def test_multicut_caption_rebasing_zero_drift_and_no_cross_cut_merge():
    # 3 non-contiguous segments: [10-16] (6s), [28-36] (8s), [52-64] (12s) -> total 26s
    segs = [(10.0, 16.0), (28.0, 36.0), (52.0, 64.0)]
    words = [
        (0, 15.0, 15.5, "first"),
        (1, 15.6, 15.9, "end"),
        (2, 28.1, 28.5, "second"),   # right across cut boundary (15.9 -> 28.1 source; 5.9 -> 6.1 output!)
        (3, 52.0, 52.4, "third"),    # right across second cut (14.0 output)
        (4, 52.5, 52.9, "climax"),
        (5, 20.0, 21.0, "dropped"),  # in gap -> MUST NOT appear
    ]
    rebased = ce.rebase_captions(words, segs)
    assert [w["text"] for w in rebased] == ["first", "end", "second", "third", "climax"]
    assert rebased[0]["start"] == 5.0
    assert rebased[2]["start"] == 6.1
    assert rebased[3]["start"] == 14.0

    chunks = ce.chunk_captions(rebased, max_words=3, max_gap=0.4)
    # Words across jump cuts MUST NEVER merge into one chunk even though output gap is only 0.2s!
    assert chunks[0][3] == "first end"
    assert chunks[1][3] == "second"
    assert chunks[2][3] == "third climax"


def test_fit_budget_backwards_from_climax_never_drops_climax_or_payoff():
    # Build 22 units across 85s (~3.86s each); climax at ~62s (U16), payoff U17
    units = []
    for idx in range(22):
        a = round(idx * (85.0 / 22.0), 3)
        b = round((idx + 1) * (85.0 / 22.0), 3)
        units.append({
            "id": f"U{idx:02d}", "index": idx, "start": a, "end": b,
            "flags": [], "black": False, "static": False, "downed": False,
            "game": 0.2 if idx < 12 else 0.9, "mic": 0.2 if idx < 12 else 0.9,
            "peak_game_sec": (a + b) / 2.0, "words": [],
        })
    keep = [{"u": f"U{i:02d}", "p": 1 if i < 8 else (2 if i < 14 else 3)} for i in range(18)]
    kept = ce.fit_budget(units, keep, "U16", "U17", soft_min=20.0, ideal_max=38.0, hard_max=45.0)
    kept_ids = {u["id"] for u in kept}
    total = sum(u["end"] - u["start"] for u in kept)
    assert "U16" in kept_ids
    assert "U17" in kept_ids
    assert 20.0 <= total <= 38.0 + 1e-3


def test_dead_runs_extend_tail_and_downed_cap():
    # 12 frames at 2 fps = 6s:
    # 0..3 (0-2s): normal bright saturated frame
    # 4..7 (2-4s): desaturated bright frame (DOWNED)
    # 8..11 (4-6s): pure black frame (BLACK)
    frames = np.zeros((12, 30, 40, 3), dtype=np.uint8)
    for idx in range(4):
        frames[idx] = (190 + idx * 10, 60, 40)        # colorful moving gameplay
        frames[4 + idx] = (120 + idx * 8, 120 + idx * 8, 120 + idx * 8)  # desaturated moving downed
    frames[8:12] = (5, 5, 5)                          # black (luma=5 < 16)
    runs = ce.dead_runs(frames, 100.0, fps=2.0, baseline_sat=0.6, min_run_sec=1.5)
    kinds = [r["kind"] for r in runs]
    assert "downed" in kinds and "black" in kinds

    # extend_tail finishes active mid-sentence reaction (+2.2s) and STOPS before black/static run at 124.0s!
    words = [(0, 119.5, 121.0, "bhai"), (1, 121.1, 122.2, "gaya")]
    ext1 = ce.extend_tail([(100.0, 120.0)], words, mic_rms=[], game_rms=[], runs=[])
    assert ext1[0][1] == ce.quantize_60(122.2)

    ext2 = ce.extend_tail(
        [(100.0, 120.0)], words,
        mic_rms=[(122.3, 0.9), (123.5, 0.9)],
        runs=[{"kind": "static", "start": 122.8, "end": 128.0}],
    )
    assert ext2[0][1] <= ce.quantize_60(122.8)

    # Non-locked downed units capped at 3.0s total in fit_budget.
    d_units = [
        {"id": "U00", "index": 0, "start": 0.0, "end": 2.5, "flags": ["DOWNED"], "black": False, "static": False, "downed": True, "game": 0.2, "mic": 0.2, "peak_game_sec": 1.0, "words": []},
        {"id": "U01", "index": 1, "start": 2.5, "end": 5.0, "flags": ["DOWNED"], "black": False, "static": False, "downed": True, "game": 0.3, "mic": 0.3, "peak_game_sec": 3.5, "words": []},
        {"id": "U02", "index": 2, "start": 5.0, "end": 10.0, "flags": [], "black": False, "static": False, "downed": False, "game": 0.9, "mic": 0.9, "peak_game_sec": 7.0, "words": []},
    ]
    kept = ce.fit_budget(d_units, [{"u": "U00", "p": 2}, {"u": "U01", "p": 2}, {"u": "U02", "p": 3}], "U02", "U02", max_downed=3.0)
    downed_total = sum(u["end"] - u["start"] for u in kept if u["downed"])
    assert downed_total <= 3.0


def test_resolve_unit_sfx_anchors_jumpcut_whoosh_and_spacing():
    units = {
        "U00": {"id": "U00", "start": 10.0, "end": 15.0},
        "U01": {"id": "U01", "start": 30.0, "end": 35.0},
        "U02": {"id": "U02", "start": 50.0, "end": 55.0},
    }
    segs = [(10.0, 15.0), (30.0, 35.0), (50.0, 55.0)]  # stitched: [0-5], [5-10], [10-15]
    game_rms = [(10.0, 0.1), (32.4, 0.98), (52.0, 0.5)]
    raw_sfx = [
        {"u": "U01", "anchor": "impact", "name": "boom"},
        {"u": "U02", "anchor": "cut", "name": "bonk"},
    ]
    out = ce.resolve_unit_sfx(raw_sfx, units, segs, game_rms, min_gap=2.0, max_sfx=4)
    # boom -> vine_boom at stitched peak 5.0 + (32.4 - 30.0) = 7.4s
    assert any(e["cue"] == "vine_boom" and e["relative_sec"] == 7.4 for e in out)
    # bonk -> cartoon_bonk at stitched U02 cut = 10.0s
    assert any(e["cue"] == "cartoon_bonk" and e["relative_sec"] == 10.0 for e in out)
    # Opening whoosh added at 0.05s, no random forced vine booms!
    assert out[0] == {"relative_sec": 0.05, "category": "transitions", "cue": "whoosh"}
    assert sum(1 for e in out if e["cue"] == "vine_boom") == 1
    for a, b in zip(out, out[1:]):
        assert b["relative_sec"] - a["relative_sec"] >= 2.0


def test_whisper_loader_falls_back_to_small_on_cuda_oom(monkeypatch):
    monkeypatch.setenv("WHISPER_MODEL", "large-v3-turbo")
    monkeypatch.setenv("WHISPER_COMPUTE_TYPE", "int8_float16")
    monkeypatch.setenv("WHISPER_FALLBACK_MODEL", "small")
    monkeypatch.setenv("WHISPER_FALLBACK_COMPUTE_TYPE", "int8")
    calls = []

    def fake_whisper(name, device=None, compute_type=None, download_root=None):
        calls.append((name, compute_type))
        if name == "large-v3-turbo":
            raise RuntimeError("CUDA out of memory")
        return MagicMock(name="small-model")

    with patch.object(ce, "_clear_cuda_cache") as clr:
        model, used = ce.load_whisper_model(model_cls=fake_whisper)

    assert used == "small"
    assert calls == [("large-v3-turbo", "int8_float16"), ("small", "int8")]
    clr.assert_called_once()


def test_schema_strips_additional_properties_and_single_call_passes_sheet_and_audio(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACH_MIC_AUDIO_TO_LLM", "true")
    schema = ce.build_unit_response_schema(["simple_whoosh", "vine_boom"], strip_extra=True)

    def _has_additional(node):
        if isinstance(node, dict):
            return "additionalProperties" in node or any(_has_additional(v) for v in node.values())
        if isinstance(node, list):
            return any(_has_additional(i) for i in node)
        return False

    assert _has_additional(schema) is False
    # Property ordering commits to climax BEFORE keep setup!
    props = list(schema["properties"].keys())
    assert props.index("climax_unit") < props.index("keep")
    assert props.index("payoff_end_unit") < props.index("keep")

    sheet = tmp_path / "unit_sheet.jpg"
    sheet.write_bytes(b"\xff\xd8\xff\xe0fakejpg")
    mp3 = tmp_path / "mic.mp3"
    mp3.write_bytes(b"ID3fakemp3")
    units = [
        {"id": f"U{i:02d}", "index": i, "start": i * 4.0, "end": (i + 1) * 4.0,
         "flags": [], "black": False, "static": False, "downed": False,
         "game": 0.8, "mic": 0.8, "peak_game_sec": i * 4.0 + 2.0, "words": []}
        for i in range(6)
    ]
    captured = []

    def fake_llm(sys_prompt, user_content):
        captured.append((sys_prompt, user_content))
        return {
            "decision": "APPROVE",
            "reason": "Clean shootout crash",
            "climax_unit": "U04",
            "payoff_end_unit": "U05",
            "keep": [{"u": f"U{i:02d}", "p": 3} for i in range(6)],
            "hook": "Chopper crash ho gaya bhai",
            "youtube_title": "Chopper Crash Ho Gaya",
            "youtube_description": "Pilot kaun tha bhai?\n\n#FarCry5 #HindiGaming #Shorts",
            "sfx": [{"u": "U04", "anchor": "impact", "name": "vine_boom"}],
            "fixes": [],
        }

    out = editor.evaluate_unit_candidate(
        mode="coop_hindi", game="Far Cry 5", units=units, words=[],
        contact_sheet_path=sheet, mic_audio_path=mp3, llm_call=fake_llm,
    )
    assert len(captured) == 1
    types = [part["type"] for part in captured[0][1]]
    assert types == ["text", "image_url", "input_audio"]
    assert out["status"] == "ok" and out["decision"] == "APPROVE"
    assert out["has_audio"] is True and out["multimodal"] is True
    assert out["plan"]["pre_rebased"] is True
    assert out["plan"]["duration"] == 24.0
