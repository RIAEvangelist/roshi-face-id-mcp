"""Local ONNX face detection (YuNet) & recognition (SFace) model cache for Roshi's Face ID MCP.

Models are downloaded lazily and atomically into `<TWiN/Roshi-MCP>/face-id/models/`
(never committed into source repositories). Runs 100% locally on CPU (~0 MB GPU VRAM,
~15-25 ms/frame) with permissive open-source licenses (MIT / Apache-2.0) via OpenCV Zoo.
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from pathlib import Path
from typing import Any

from .config import ensure_private_dir, get_models_dir

MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "yunet_detector": {
        "filename": "face_detection_yunet_2023mar.onnx",
        "url": "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "min_bytes": 150_000,
        "size_hint_bytes": 232_589,
        "description": "OpenCV Zoo YuNet ultra-fast multi-face detector + 5-point landmarks (~232 KB, CPU ~3 ms)",
        "license": "MIT",
    },
    "sface_recognizer": {
        "filename": "face_recognition_sface_2021dec.onnx",
        "url": "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "min_bytes": 20_000_000,
        "size_hint_bytes": 38_696_353,
        "description": "OpenCV Zoo SFace ArcFace-trained 128-D L2-normalized face embedding ONNX (~38.7 MB, ~0 MB VRAM)",
        "license": "Apache-2.0",
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def get_model_path(model_key: str, models_dir: Path | str | None = None) -> Path:
    spec = MODEL_CATALOG[model_key]
    base = ensure_private_dir(get_models_dir(models_dir))
    return base / spec["filename"]


def get_models_status(models_dir: Path | str | None = None) -> dict[str, Any]:
    base = ensure_private_dir(get_models_dir(models_dir))
    items: dict[str, Any] = {}
    all_ready = True
    for key, spec in MODEL_CATALOG.items():
        p = base / spec["filename"]
        exists = p.is_file() and p.stat().st_size >= int(spec["min_bytes"])
        if not exists:
            all_ready = False
        items[key] = {
            "key": key,
            "filename": spec["filename"],
            "path": str(p),
            "downloaded": exists,
            "size_bytes": p.stat().st_size if exists else 0,
            "size_hint_bytes": spec["size_hint_bytes"],
            "description": spec["description"],
            "license": spec["license"],
        }
    return {"models_dir": str(base), "all_ready": all_ready, "models": items}


def ensure_model_downloaded(
    model_key: str,
    *,
    models_dir: Path | str | None = None,
    timeout: float = 60.0,
) -> Path:
    """Download an official OpenCV Zoo ONNX model atomically if not already cached locally."""
    spec = MODEL_CATALOG[model_key]
    target = get_model_path(model_key, models_dir)
    min_bytes = int(spec["min_bytes"])
    if target.is_file() and target.stat().st_size >= min_bytes:
        return target

    tmp = target.with_suffix(target.suffix + f".{os.getpid()}.part")
    req = urllib.request.Request(
        spec["url"],
        headers={"User-Agent": "roshi-face-id-mcp/0.1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
            while True:
                buf = resp.read(1 << 16)
                if not buf:
                    break
                out.write(buf)
        if tmp.stat().st_size < min_bytes:
            raise RuntimeError(
                f"Downloaded model {model_key} is unexpectedly small ({tmp.stat().st_size} bytes < {min_bytes})."
            )
        os.replace(tmp, target)
        return target
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def ensure_all_local_models(models_dir: Path | str | None = None) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for key in MODEL_CATALOG:
        try:
            p = ensure_model_downloaded(key, models_dir=models_dir)
            results[key] = {"status": "ready", "path": str(p), "size_bytes": p.stat().st_size}
        except Exception as exc:
            results[key] = {"status": "error", "error": str(exc)}
    return results
