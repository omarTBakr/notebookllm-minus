"""Download the models into SPEECH_MODELS_DIR on first use, and check them."""

import hashlib
import logging
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .catalog import (
    ARABIC_WHISPER_DIRNAME,
    CATT_FILES,
    CATT_URL,
    TINYVOCA_FILES,
    TINYVOCA_REPO,
    TINYVOCA_REVISION,
    VAD_SHA256,
    VAD_URL,
    WHISPER_REPO,
    WHISPER_REVISION,
    Bundle,
)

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


def tinyvoca_dir(models_dir: Path, bundle: Bundle) -> Path:
    """tiny-voca's folder (model.onnx, model.json, catt/), downloaded and checked if it is not there yet."""
    root = models_dir / "voices"
    folder = root / bundle.name
    if (folder / "model.onnx").exists() and all((folder / "catt" / name).exists() for name in CATT_FILES):
        return folder
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        staged = Path(scratch) / bundle.name
        (staged / "catt").mkdir(parents=True)
        for path, digest in TINYVOCA_FILES.items():
            target = staged / Path(path).name
            _download(f"https://huggingface.co/{TINYVOCA_REPO}/resolve/{TINYVOCA_REVISION}/{path}", target)
            verify(target, digest)
        archive = Path(scratch) / "catt.zip"
        _download(CATT_URL, archive)
        with zipfile.ZipFile(archive) as zipped:
            # Only the two files we expect, by name: nothing else leaves the archive.
            for name, digest in CATT_FILES.items():
                (staged / "catt" / name).write_bytes(zipped.read(name))
                verify(staged / "catt" / name, digest)
        if folder.exists():
            shutil.rmtree(folder)
        staged.rename(folder)
    return folder


def arabic_whisper_dir(models_dir: Path) -> Path | None:
    """The converted Arabic-dialectal Whisper, or None when convert_arabic_whisper.sh has not run."""
    folder = models_dir / ARABIC_WHISPER_DIRNAME
    return folder if (folder / "model.bin").exists() else None
