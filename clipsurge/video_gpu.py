# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Use NVIDIA video engines opportunistically, leaving room for other GPU clients."""
import ctypes
import logging
import os
import subprocess
import threading
from contextvars import ContextVar
from functools import lru_cache, wraps

START_FREE_MIB = 2304
MIN_FREE_MIB = 1536
_active = ContextVar("using_video_gpu", default=False)
_slot = threading.Lock()
log = logging.getLogger(__name__)


class HardwareFailure(RuntimeError):
    pass


class _Memory(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in ("total", "free", "used")]


@lru_cache(maxsize=1)
def _device():
    try:
        if os.name == "nt":
            nvml = ctypes.WinDLL("nvml.dll", winmode=0x800)  # System32
        else:
            nvml = ctypes.CDLL("libnvidia-ml.so.1")
        handle = ctypes.c_void_p()
        if nvml.nvmlInit_v2() == 0 and nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle)) == 0:
            return nvml, handle
    except (OSError, AttributeError):
        pass
    return None


def free_mib():
    device = _device()
    if device is None:
        return 0
    nvml, handle = device
    memory = _Memory()
    if nvml.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)) != 0:
        return 0
    return memory.free // (1024 * 1024)


def available():
    from .settings import get
    return free_mib() >= START_FREE_MIB and get()["video"]["encoder"] != "x264"


def accelerated(function):
    """On GPU failure retry from the start with fresh decoder and analysis state."""
    @wraps(function)
    def run(*args, **kwargs):
        if not _active.get() and _slot.acquire(blocking=False):
            try:
                if available():
                    token = _active.set(True)
                    try:
                        return function(*args, **kwargs)
                    except HardwareFailure as exc:
                        log.warning("%s. Retrying on CPU.", exc)
                    finally:
                        _active.reset(token)
            finally:
                _slot.release()
        return function(*args, **kwargs)
    return run


def video_command(command):
    """Transform the first video input only. Keep frames accessible to CPU filters."""
    if not _active.get() or "-i" not in command or "-vn" in command:
        return command
    if any(flag in command and command[command.index(flag) + 1] == "copy" for flag in ("-c", "-c:v")):
        return command
    args = list(command)
    first_input = args.index("-i")
    args[first_input:first_input] = ["-hwaccel", "cuda", "-hwaccel_device", "0"]
    if "libx264" in args:
        index = args.index("libx264")
        preset = args[args.index("-preset") + 1]
        quality = args[args.index("-crf") + 1]
        end = args.index("-crf") + 2
        args[index:end] = ["h264_nvenc", "-gpu", "0", "-preset", "p1" if preset == "ultrafast" else "p5",
                           "-rc", "vbr", "-cq", "21" if quality == "20" else quality,
                           "-b:v", "0", "-rc-lookahead", "0", "-surfaces", "8"]
    return args


@accelerated
def run_video(command, **kwargs):
    """Short auxiliary operations with a software fallback."""
    args = video_command(command)
    if args is command:
        return subprocess.run(command, **kwargs)
    import time
    timeout = kwargs.pop("timeout", None)
    if kwargs.pop("capture_output", False):
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + timeout if timeout else None
    with subprocess.Popen(args, **kwargs) as proc:
        try:
            while True:
                try:
                    out, err = proc.communicate(timeout=min(2, max(0, deadline-time.monotonic())) if deadline else 2)
                    break
                except subprocess.TimeoutExpired:
                    if deadline and time.monotonic() >= deadline:
                        raise
                    if free_mib() < MIN_FREE_MIB:
                        raise HardwareFailure("GPU memory headroom is low")
        except BaseException:
            proc.kill()
            proc.communicate()
            raise
        result = subprocess.CompletedProcess(args, proc.returncode, out, err)
    if result.returncode:
        raise HardwareFailure("Hardware video processing failed")
    return result


class _SeekingCapture:
    """Release the hardware decoder before the next seek under memory pressure."""
    def __init__(self, source, capture):
        self.source = source
        self.capture = capture
        self.hardware = True

    def __getattr__(self, name):
        return getattr(self.capture, name)

    def set(self, key, value):
        if self.hardware and free_mib() < MIN_FREE_MIB:
            import cv2
            self.capture.release()
            self.hardware = False
            self.capture = cv2.VideoCapture(str(self.source))
        return self.capture.set(key, value)


def open_capture(source):
    import cv2
    if os.name == "nt" and available():
        try:
            capture = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG,
                                       [cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_D3D11])
            if capture.isOpened():
                return _SeekingCapture(source, capture)
            capture.release()
        except (cv2.error, AttributeError):
            pass
    return cv2.VideoCapture(str(source))
