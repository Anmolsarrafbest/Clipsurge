"""Coordinate background analysis and rendering within a checkout."""
import errno
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

LOCK_PATH = Path(__file__).resolve().parent.parent / "data" / "media-worker.lock"


@contextmanager
def media_worker():
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def check_render_space(destination):
    """Fail before starting an encode if the destination is nearly full."""
    destination = Path(destination)
    while not destination.exists():
        destination = destination.parent
    minimum_free = 64 * 1024 * 1024
    if shutil.disk_usage(destination).free < minimum_free:
        raise OSError(errno.ENOSPC, "Less than 64 MiB available for rendering", str(destination))
