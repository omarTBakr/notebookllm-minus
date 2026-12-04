"""GPU when it is free, CPU otherwise.

The answer model (Ollama) shares the one GPU. Whisper takes about 1.5 GB of it,
so it moves to the GPU only when that much and a margin are free, and stays on
the CPU otherwise. Once on the GPU it stays there: its own memory counts as
used, so a low free figure then means nothing. A CUDA error moves it back.
"""

import shutil
import subprocess
from collections.abc import Callable


def free_vram_mb() -> int | None:
    """Free memory on the first NVIDIA GPU, or None where there is none (as in Docker Desktop)."""
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
        return int(out.splitlines()[0].strip())
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return None


def cuda_usable() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001 - any failure to load CUDA means CPU
        return False


class DevicePolicy:
    def __init__(
        self,
        mode: str,
        min_free_mb: int,
        probe: Callable[[], int | None] = free_vram_mb,
        has_cuda: Callable[[], bool] = cuda_usable,
    ) -> None:
        if mode not in ("auto", "cpu", "cuda"):
            raise ValueError(f"SPEECH_DEVICE must be auto, cpu or cuda, not {mode!r}")
        self.mode = mode
        self.min_free_mb = min_free_mb
        self._probe = probe
        self._has_cuda = has_cuda

    def choose(self, current: str | None) -> str:
        """The device Whisper should be on now, given where it is (None before the first load)."""
        if self.mode == "cpu":
            return "cpu"
        if self.mode == "cuda":
            return "cuda"
        if current == "cuda":
            return "cuda"
        free = self._probe()
        if free is not None and free >= self.min_free_mb and self._has_cuda():
            return "cuda"
        return "cpu"
