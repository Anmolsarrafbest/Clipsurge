# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Coordinate background analysis and rendering within a checkout."""
import errno
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from . import video_gpu

LOCK_PATH = Path(__file__).resolve().parent.parent / "data" / "media-worker.lock"


class MediaWorkerBusy(TimeoutError):
    """Another encoder still owns the shared worker."""


@contextmanager
def media_worker(cancelled=None, timeout=3600):
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with LOCK_PATH.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            def acquire():
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        while True:
            if cancelled:
                cancelled()
            try:
                acquire()
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise MediaWorkerBusy("Timed out waiting for the media worker lock") from exc
                time.sleep(1)
        yield


def check_render_space(destination, duration=0, copies=1, *, bytes_per_second=4_500_000, faststart=False):
    """Check estimated workspace requirements before an encode (36 Mbps default; doubles peak for +faststart)."""
    destination = Path(destination).absolute()
    while not destination.exists():
        destination = destination.parent
    factor = copies * (2 if faststart else 1)
    required = 64 * 1024 * 1024 + int(duration * factor * bytes_per_second)
    if shutil.disk_usage(destination).free < required:
        raise OSError(errno.ENOSPC, f"Rendering needs an estimated {required // 2**20} MiB free",
                      str(destination))


class MediaStalled(TimeoutError):
    """FFmpeg stopped advancing even though its process was still running."""


@contextmanager
def watched_ffmpeg(command, stage, *, idle_seconds=None, **options):
    """Allow long jobs while interrupting even a blocked pipe read after inactivity."""
    if idle_seconds is None:
        idle_seconds = int(os.environ.get("CLIPSURGE_FFMPEG_IDLE_SECONDS", "300"))
    if idle_seconds <= 0:
        raise ValueError("FFmpeg idle timeout must be positive")
    args = video_gpu.video_command(command)
    hardware = args is not command
    pressure = False
    finished = threading.Event()
    last_progress = time.monotonic()
    stalled = False

    def advance():
        nonlocal last_progress
        last_progress = time.monotonic()

    def monitor():
        nonlocal stalled, pressure
        while True:
            remaining = last_progress + idle_seconds - time.monotonic()
            if remaining <= 0:
                if process.poll() is None:
                    stalled = True
                    process.kill()
                return
            if hardware and video_gpu.free_mib() < video_gpu.MIN_FREE_MIB:
                if process.poll() is None:
                    pressure = True
                    process.kill()
                return
            if finished.wait(min(remaining, 2) if hardware else remaining):
                return

    with subprocess.Popen(args, stdout=subprocess.PIPE, **options) as process:
        advance()
        watcher = threading.Thread(target=monitor, name="FFmpeg watchdog", daemon=True)
        watcher.start()
        try:
            yield process, advance
            process.wait()
        finally:
            finished.set()
            watcher.join()
            aborted = process.poll() is None
            if aborted:
                process.kill()
            process.wait()
            if pressure:
                raise video_gpu.HardwareFailure(f"{stage}: GPU memory headroom is low")
            if hardware and process.returncode and not aborted and not stalled:
                raise video_gpu.HardwareFailure(f"{stage}: hardware FFmpeg failed")
            if stalled:
                raise MediaStalled(f"{stage}: FFmpeg made no progress for {idle_seconds:g} seconds")


def encode_video(command, *, cwd=None, env=None, on_time=None, stage="Video encoding"):
    runner = _encode
    if "libx264" in command:
        runner = video_gpu.accelerated(_encode)
    runner(command, cwd=cwd, env=env, on_time=on_time, stage=stage)


def _encode(command, *, cwd=None, env=None, on_time=None, stage="Video encoding"):
    """Read FFmpeg's media time and frame counters. Repeated reports do not reset the timer."""
    args = [command[0], "-progress", "pipe:1", "-nostats", *command[1:]]
    counters = {}
    tail = deque(maxlen=10)
    with watched_ffmpeg(args, stage, cwd=cwd, env=env, text=True, errors="replace",
                        stderr=subprocess.STDOUT) as (process, advance):
        for line in process.stdout:
            key, _, value = line.partition("=")
            if key not in ("out_time_us", "frame"):
                if "=" not in line[:20]:
                    tail.append(line)
                continue
            try:
                current = int(value)
            except ValueError:
                continue
            if current > counters.get(key, -1):
                advance()
                counters[key] = current
                if key == "out_time_us" and on_time:
                    on_time(current / 1e6)
    if process.returncode:
        raise RuntimeError(f"{stage} failed: " + "".join(tail)[-400:])
