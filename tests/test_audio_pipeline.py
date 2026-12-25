import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from GameplayAutomation.tools import (
    audio_cleanup,
    audio_intake,
    audio_mix,
    content_modes,
    vertical_renderer,
)


def test_classify_stream_rules_and_gain_cap():
    assert audio_intake.classify_stream(-70.0, -55.0) == ("silent", 0.0)
    assert audio_intake.classify_stream(-45.0, -22.0) == ("quiet", 4.0)
    assert audio_intake.classify_stream(-50.0, -42.0) == ("quiet", 16.0)  # capped at +16.0 dB
    assert audio_intake.classify_stream(-10.0, -0.2) == ("hot", 0.0)
    assert audio_intake.classify_stream(-22.0, -4.0) == ("ok", 0.0)


def test_inspect_recording_audio_detects_sync_drift_and_blocks_all_silent(tmp_path):
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"fake")
    fake_probe = json.dumps({
        "format": {"duration": "300.0"},
        "streams": [
            {"codec_type": "video", "index": 0, "duration": "300.0"},
            {"codec_type": "audio", "index": 1, "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "290.0"},
        ],
    }).encode("utf-8")

    with patch.object(audio_intake.subprocess, "check_output", return_value=fake_probe), \
         patch.object(audio_intake, "_volumedetect_window", return_value=(-75.0, -60.0)):
        report = audio_intake.inspect_recording_audio(src, sample_count=3)

    assert report["usable_for_shorts"] is False
    assert report["block_reason"] is not None
    assert report["streams"][0]["classification"] == "silent"
    assert report["streams"][0]["av_sync_ok"] is False
    assert any("differs from video" in w for w in report["warnings"])


def test_prepare_asr_wav_refuses_silent_and_conditions_quiet(tmp_path):
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"fake")
    silent = audio_intake.prepare_asr_wav(
        src, 1, intake_stream={"classification": "silent", "recommended_gain_db": 16.0}
    )
    assert silent == {"status": "silent", "path": None, "classification": "silent", "gain_db": 0.0}

    out = tmp_path / "asr.wav"
    with patch.object(audio_intake.subprocess, "run") as mocked:
        ok = audio_intake.prepare_asr_wav(
            src, 1, out_wav=out, intake_stream={"classification": "quiet", "recommended_gain_db": 14.0}
        )
    assert ok["status"] == "ok" and ok["gain_db"] == 14.0
    cmd = mocked.call_args.args[0]
    af = cmd[cmd.index("-af") + 1]
    assert "highpass=f=90" in af and "lowpass=f=7600" in af and "volume=14.0dB" in af


def test_stage1_mastering_and_auto_gain_remix():
    filters = []
    audio_mix.finish(filters, content_modes.COOP, 1, 20.0, Path("bgm.mp3"))
    assert "loudnorm=I=-14:TP=-1.0:LRA=11" in ";".join(filters)

    cmd = audio_cleanup.build_remix_command(
        Path("voc.wav"), Path("novoc.wav"), None, Path("out.wav"), auto_gain_db=12.5
    )
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "volume=12.5dB," in fc


def test_stage2_qa_check_render_blocks_silence_and_warns_clipping(tmp_path):
    vid = tmp_path / "short.mp4"
    vid.write_bytes(b"mp4")
    good_probe = {
        "format": {"duration": "20.0", "tags": {"comment": "path-b-v1 coop_hindi"}},
        "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920, "avg_frame_rate": "60/1", "duration": "20.0"},
            {"codec_type": "audio", "duration": "20.0"},
        ],
    }
    with patch.object(vertical_renderer, "probe", return_value=good_probe), \
         patch.object(vertical_renderer.subprocess, "run", return_value=MagicMock(stderr="mean_volume: -60.0 dB\nmax_volume: -50.0 dB")):
        with pytest.raises(ValueError, match="silent"):
            vertical_renderer.qa_check_render(vid, content_modes.COOP)

    with patch.object(vertical_renderer, "probe", return_value=good_probe), \
         patch.object(vertical_renderer.subprocess, "run", return_value=MagicMock(stderr="mean_volume: -14.2 dB\nmax_volume: -0.1 dB")):
        qa = vertical_renderer.qa_check_render(vid, content_modes.COOP)
    assert qa["ok"] is True
    assert qa["warnings"]
