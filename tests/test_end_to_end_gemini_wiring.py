import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from GameplayAutomation import run_gameplay
from GameplayAutomation.tools import coop_candidates


def test_delta_force_run_recording_routes_approve_reject_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("HEAD_SHORTS_EDITOR_LLM", "true")
    src = tmp_path / "df.mp4"
    src.write_bytes(b"mp4")
    out_dir = tmp_path / "exports"

    reels = [
        [{"start": 10.0, "end": 22.0, "kill_cues": 3, "first_cue": 11.0}],
        [{"start": 40.0, "end": 52.0, "kill_cues": 2, "first_cue": 41.0}],
        [{"start": 80.0, "end": 92.0, "kill_cues": 3, "first_cue": 81.0}],
    ]
    eval_outcomes = [
        {"status": "ok", "decision": "APPROVE", "result": {"decision": "APPROVE", "top_hook_text": "Chopper gayab", "youtube_title": "Chopper 1 Sec Mein Gayab"}},
        {"status": "ok", "decision": "REJECT", "result": {"decision": "REJECT", "reject_reason": "Weak 1v1"}},
        {"status": "fallback_classic", "fallback_used": True, "decision": None},
    ]

    def fake_info(path):
        if Path(path) == src:
            return {"format": {"duration": "200.0"}, "streams": [{"codec_type": "video", "width": 1920, "height": 1080}, {"codec_type": "audio"}]}
        return {"format": {"duration": "12.0"}, "streams": [{"codec_type": "video", "width": 1080, "height": 1920}]}

    with patch.object(run_gameplay, "media_info", side_effect=fake_info), \
         patch.object(run_gameplay, "detect", return_value=[]), \
         patch.object(run_gameplay.game_presets, "delta_force_reels", return_value=reels), \
         patch.object(run_gameplay.game_presets, "delta_force_full_heading", return_value=("Delta Force", 10.0)), \
         patch.object(run_gameplay.game_presets, "render_delta_force") as render_mock, \
         patch("head_shorts_editor.evaluate_candidate", side_effect=eval_outcomes) as eval_mock:
        status, rendered = run_gameplay.run_recording(src, "Delta Force", out_dir)

    assert status == "awaiting-upload"
    assert eval_mock.call_count == 3
    # Only #1 (APPROVE) and #3 (fallback_classic) rendered; #2 (REJECT) was skipped!
    assert render_mock.call_count == 2
    assert len(rendered) == 2
    assert render_mock.call_args_list[0].kwargs["editorial"]["top_hook_text"] == "Chopper gayab"
    assert render_mock.call_args_list[1].kwargs["editorial"] is None


def test_shadowplay_2track_auto_detected_and_staged_with_gemini(tmp_path):
    src = tmp_path / "fc5.mp4"
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    fake_report = {
        "streams": [
            {"audio_index": 0, "classification": "ok", "recommended_gain_db": 0.0},
            {"audio_index": 1, "classification": "quiet", "recommended_gain_db": 14.0},
        ]
    }
    fake_segs = [
        {"start": 10.0, "end": 14.0, "text": "bhai gaadi dekh!"},
        {"start": 15.0, "end": 22.0, "text": "are kya scene hai yaar!"},
    ]
    fake_ev = {
        "status": "ok", "decision": "APPROVE",
        "result": {"decision": "APPROVE", "top_hook_text": "Gaadi gayab bhai", "segments": [{"start_sec": 10.0, "end_sec": 30.0}]},
    }
    out_dir = tmp_path / "coop_stage"

    with patch("GameplayAutomation.tools.audio_intake.inspect_recording_audio", return_value=fake_report), \
         patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav), "gain_db": 14.0}) as prep_mock, \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=fake_segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=120.0), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", return_value=fake_ev) as eval_mock:
        data = coop_candidates.stage(src, "Far Cry 5", None, out_dir, use_llm=True, review_dir=tmp_path / "rq")

    assert data["shadowplay_2track"] is True
    assert data["isolated"] == {"me": 1}
    assert "hold" not in data
    prep_mock.assert_called_once()
    eval_mock.assert_called_once()
    assert data["candidates"][0]["editorial"]["decision"] == "APPROVE"


def test_unknown_game_solo_1track_routes_to_gemini_and_vertical_renderer(tmp_path, monkeypatch):
    monkeypatch.setenv("HEAD_SHORTS_EDITOR_LLM", "true")
    src = tmp_path / "UnknownGame2027" / "clip.mp4"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"mp4")
    out_dir = tmp_path / "exports"

    def fake_info(path):
        if Path(path) == src:
            return {"format": {"duration": "120.0"}, "streams": [{"codec_type": "video", "width": 1920, "height": 1080}, {"codec_type": "audio"}]}
        return {"format": {"duration": "14.0"}, "streams": [{"codec_type": "video", "width": 1080, "height": 1920}]}

    fake_ev = {
        "status": "ok",
        "decision": "APPROVE",
        "result": {
            "decision": "APPROVE",
            "top_hook_text": "Ye kya clutch tha bhai",
            "youtube_title": "UnknownGame2027 Clutch Moment",
            "youtube_description": "Bhai pura lobby saaf!\n\n#UnknownGame2027 #HindiGaming #Shorts",
            "segments": [{"start_sec": 20.0, "end_sec": 34.0}],
            "silent_callouts": [{"relative_start_sec": 2.0, "relative_end_sec": 3.5, "text": "Pehla gaya"}],
        },
    }

    with patch.object(run_gameplay, "media_info", side_effect=fake_info), \
         patch.object(run_gameplay, "general_candidates", return_value=[(20.0, 10.0)]), \
         patch.object(run_gameplay.game_presets, "choose_window", return_value=(20.0, 14.0)), \
         patch("head_shorts_editor.evaluate_candidate", return_value=fake_ev) as eval_mock, \
         patch("vertical_renderer.render", return_value=14.0) as render_mock:
        status, rendered = run_gameplay.run_recording(src, "UnknownGame2027", out_dir)

    assert status == "awaiting-upload"
    assert rendered == str(out_dir / "gameplay-reel.mp4")
    eval_mock.assert_called_once()
    assert eval_mock.call_args.kwargs["mode"] == "solo_silent"
    assert eval_mock.call_args.kwargs["game"] == "UnknownGame2027"
    render_mock.assert_called_once()
    assert render_mock.call_args.kwargs["editorial"]["top_hook_text"] == "Ye kya clutch tha bhai"
    meta = json.loads((out_dir / "source.json").read_text(encoding="utf-8"))
    assert meta["mode"] == "solo_silent"
    assert meta["game"] == "UnknownGame2027"


def test_unknown_game_2track_shadowplay_auto_detects_stream1_and_routes_coop_gemini(tmp_path):
    src = tmp_path / "UnknownGame2027" / "clip.mp4"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"video")
    fake_wav = tmp_path / "asr.wav"
    fake_wav.write_bytes(b"RIFF")
    fake_report = {
        "streams": [
            {"audio_index": 0, "classification": "ok", "recommended_gain_db": 0.0},
            {"audio_index": 1, "classification": "quiet", "recommended_gain_db": 12.0},
        ]
    }
    fake_segs = [
        {"start": 5.0, "end": 12.0, "text": "bhai samne banda hai!"},
        {"start": 13.0, "end": 26.0, "text": "are bhaag ja scene ho gaya!"},
    ]
    fake_ev = {
        "status": "ok",
        "decision": "APPROVE",
        "result": {
            "decision": "APPROVE",
            "top_hook_text": "Bhaag ja bhai scene ho gaya",
            "segments": [{"start_sec": 5.0, "end_sec": 26.0}],
        },
    }
    out_dir = tmp_path / "coop_stage"

    with patch("GameplayAutomation.tools.audio_intake.inspect_recording_audio", return_value=fake_report), \
         patch("GameplayAutomation.tools.audio_intake.prepare_asr_wav", return_value={"status": "ok", "path": str(fake_wav), "gain_db": 12.0}) as prep_mock, \
         patch("faster_whisper.WhisperModel"), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._transcribe_wav", return_value=fake_segs), \
         patch("GameplayAutomation.tools.shadowplay_coop_reels._video_duration", return_value=90.0), \
         patch("GameplayAutomation.tools.head_shorts_editor.evaluate_candidate", return_value=fake_ev) as eval_mock:
        detected, _ = coop_candidates.detect_shadowplay_tracks(src)
        assert detected == {"me": 1}
        data = coop_candidates.stage(src, "UnknownGame2027", None, out_dir, use_llm=True, review_dir=tmp_path / "rq")

    assert data["shadowplay_2track"] is True
    assert data["isolated"] == {"me": 1}
    prep_mock.assert_called_once()
    eval_mock.assert_called_once()
    assert eval_mock.call_args.kwargs["mode"] == "coop_hindi"
    assert eval_mock.call_args.kwargs["game"] == "UnknownGame2027"
    assert data["candidates"][0]["editorial"]["decision"] == "APPROVE"


def test_cli_video_flag_passes_single_file_and_infers_game_root(tmp_path):
    video = tmp_path / "NewGame2027" / "match1.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"mp4")
    state = tmp_path / "state"
    output = tmp_path / "exports"

    with patch.object(run_gameplay, "run_nightly", return_value=0) as nightly_mock, \
         patch("sys.argv", ["run_gameplay.py", "--video", str(video), "--output", str(output),
                            "--state", str(state), "--local-only"]):
        rc = run_gameplay.main()

    assert rc == 0
    nightly_mock.assert_called_once()
    args, kwargs = nightly_mock.call_args
    assert args[0] == tmp_path.resolve()
    assert args[3] == 0
    assert args[4] is False
    assert kwargs["only_video"] == video.resolve()


def test_run_nightly_only_video_forwards_and_skips_other_files(tmp_path):
    game_dir = tmp_path / "SoloTestGame"
    game_dir.mkdir(parents=True)
    wanted = game_dir / "wanted.mp4"
    wanted.write_bytes(b"mp4")
    ignored = game_dir / "ignored.mp4"
    ignored.write_bytes(b"mp4")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    output_dir = tmp_path / "exports"

    with patch.object(run_gameplay, "run_recording", return_value=("no-highlights", None)) as rec_mock, \
         patch("GameplayAutomation.tools.coop_candidates.detect_shadowplay_tracks", return_value=(None, None)), \
         patch.object(run_gameplay, "try_refresh_queue"):
        rc = run_gameplay.run_nightly(tmp_path, output_dir, state_dir, 0, False, only_video=wanted)

    assert rc == 0
    rec_mock.assert_called_once()
    assert Path(rec_mock.call_args.args[0]) == wanted.resolve()
    assert rec_mock.call_args.args[1] == "SoloTestGame"
