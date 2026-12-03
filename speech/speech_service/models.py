"""Download the models into SPEECH_MODELS_DIR on first use, and check them."""

import hashlib
import logging
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from .catalog import VAD_SHA256, VAD_URL, WHISPER_REPO, WHISPER_REVISION, Bundle

logger = logging.getLogger(__name__)


class ModelIntegrityError(RuntimeError):
    """A downloaded file is not the one the catalog pins."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(path: Path, expected: str) -> None:
    actual = sha256_of(path)
    if actual != expected:
        raise ModelIntegrityError(f"{path.name}: sha256 {actual}, expected {expected}")


def _download(url: str, to: Path) -> None:
    logger.info("downloading %s", url)
    with urllib.request.urlopen(url, timeout=60) as response, to.open("wb") as out:
        shutil.copyfileobj(response, out, length=1 << 20)


def voice_dir(models_dir: Path, bundle: Bundle) -> Path:
    """The voice's folder, downloaded and checked if it is not there yet."""
    root = models_dir / "voices"
    folder = root / bundle.name
    model = folder / bundle.model
    if model.exists():
        return folder
    root.mkdir(parents=True, exist_ok=True)
    # Unpack beside the final place and rename, so a half-finished download is
    # never mistaken for a voice on the next start.
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        archive = Path(scratch) / "voice.tar.bz2"
        _download(bundle.url, archive)
        with tarfile.open(archive, mode="r:bz2") as tar:
            tar.extractall(scratch, filter="data")
        unpacked = Path(scratch) / bundle.name
        verify(unpacked / bundle.model, bundle.sha256)
        unpacked.rename(folder)
    return folder


def vad_model(models_dir: Path) -> Path:
    path = models_dir / "vad" / "silero_vad.onnx"
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    _download(VAD_URL, partial)
    verify(partial, VAD_SHA256)
    partial.rename(path)
    return path


def whisper_dir(models_dir: Path) -> Path:
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(WHISPER_REPO, revision=WHISPER_REVISION, cache_dir=str(models_dir / "whisper")))
