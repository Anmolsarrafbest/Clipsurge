# Copyright (c) 2026 unlimitedera. All Rights Reserved.
import sys

import pytest

from clipsurge import settings, video_gpu as gpu
from clipsurge.workload import watched_ffmpeg


@pytest.fixture(autouse=True)
def auto(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda: {"video": {"encoder": "auto"}})
    monkeypatch.setattr(gpu, "free_mib", lambda: 3000)


def test_encoding(monkeypatch):
    command = ["ffmpeg", "-i", "a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "b"]
    build = gpu.accelerated(gpu.video_command)
    args = build(command)
    assert args.index("cuda") < args.index("-i")
    assert "h264_nvenc" in args and "-crf" not in args
    for flags in (["-vn"], ["-c:v", "copy"], ["-c", "copy"]):
        copy = command[:3] + flags
        assert build(copy) is copy
    monkeypatch.setattr(settings, "get", lambda: {"video": {"encoder": "x264"}})
    assert build(command) is command


@pytest.mark.parametrize("free", [0, 2303])
def test_low_memory(monkeypatch, free):
    monkeypatch.setattr(gpu, "free_mib", lambda: free)
    cmd = ["ffmpeg", "-i", "a"]
    assert gpu.accelerated(gpu.video_command)(cmd) is cmd


@pytest.mark.parametrize("pressure", [True, False])
def test_retry_once(monkeypatch, pressure):
    attempts = []
    @gpu.accelerated
    def scan():
        cmd = [sys.executable, "-B", "-c", "pass", "-i", "file"]
        attempts.append("cuda" in gpu.video_command(cmd))
        if attempts[-1]:
            if pressure:
                monkeypatch.setattr(gpu, "free_mib", lambda: 1400)
                cmd[3] = "import time; time.sleep(5)"
            else:
                cmd[3] = "raise SystemExit(1)"
        with watched_ffmpeg(cmd, "test", idle_seconds=3) as (proc, advance):
            proc.stdout.read()
    scan()
    assert attempts == [True, False]


def test_pressure_during_seek(monkeypatch):
    from unittest.mock import Mock
    import cv2
    hardware, software = Mock(), Mock()
    monkeypatch.setattr(cv2, "VideoCapture", lambda source: software)
    cap = gpu._SeekingCapture("a", hardware)
    cap.set(cv2.CAP_PROP_POS_MSEC, 100)
    hardware.set.assert_called_once()
    monkeypatch.setattr(gpu, "free_mib", lambda: 1000)
    cap.set(cv2.CAP_PROP_POS_MSEC, 500)
    hardware.release.assert_called_once()
    software.set.assert_called_once_with(cv2.CAP_PROP_POS_MSEC, 500)
