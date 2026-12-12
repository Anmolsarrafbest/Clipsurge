# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Coordinate background analysis and rendering within a checkout."""
import errno
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

LOCK_PATH = Path(__file__).resolve().parent.parent / "data" / "media-worker.lock"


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
                    raise TimeoutError("Timed out waiting for the media worker lock") from exc
                time.sleep(1)
        yield


def check_render_space(destination, duration=0, copies=1):
    """Check estimated workspace requirements before an encode."""
    destination = Path(destination).absolute()
    while not destination.exists():
        destination = destination.parent
    required = 64 * 1024 * 1024 + int(duration * copies * 3_000_000)
    if shutil.disk_usage(destination).free < required:
        raise OSError(errno.ENOSPC, f"Rendering needs an estimated {required // 2**20} MiB free",
                      str(destination))
