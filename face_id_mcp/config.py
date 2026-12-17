"""Unified OS-native TWiN/Roshi storage configuration & resource guardrails for Roshi's Face ID MCP.

Storage Standard (`TWiN/Roshi-MCP`):
  - Windows: `%LOCALAPPDATA%\\TWiN\\Roshi-MCP\\face-id\\` (`state/`, `vault/`, `models/`, `exports/`, `logs/`)
  - macOS:   `~/Library/Application Support/TWiN/Roshi-MCP/face-id/`
  - Linux:   `${XDG_DATA_HOME:-~/.local/share}/TWiN/Roshi-MCP/face-id/`
  - Shared:  `<TWiN/Roshi-MCP>/shared/` (`person_registry.json`, `speaker_rosters.json`, `privacy_patterns.json`)
  - Overrides: `TWIN_ROSHI_HOME`, `ROSHI_FACE_ID_HOME`, `ROSHI_FACE_ID_STATE_DIR`,
               `ROSHI_FACE_ID_VAULT_DIR`, `ROSHI_FACE_ID_MODELS_DIR`, `ROSHI_FACE_ID_EXPORTS_DIR`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import CANONICAL_HOSTNAME, DEFAULT_DASHBOARD_PORT, DEFAULT_MCP_HTTP_PORT


def get_twin_roshi_root() -> Path:
    """Return the unified OS-native TWiN/Roshi-MCP shared storage root."""
    override = os.environ.get("TWIN_ROSHI_HOME", "").strip()
    if override:
        return Path(os.path.expanduser(override)).resolve()
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (Path(local_app) / "TWiN" / "Roshi-MCP").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "TWiN" / "Roshi-MCP").resolve()
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(xdg) / "TWiN" / "Roshi-MCP").resolve()


def get_shared_dir() -> Path:
    """Return `<TWiN/Roshi-MCP>/shared/` for cross-MCP registries and shared rosters."""
    return get_twin_roshi_root() / "shared"


def get_service_root() -> Path:
    """Return `<TWiN/Roshi-MCP>/face-id/` (overridable via `ROSHI_FACE_ID_HOME`)."""
    override = os.environ.get("ROSHI_FACE_ID_HOME", "").strip()
    if override:
        return Path(os.path.expanduser(override)).resolve()
    return get_twin_roshi_root() / "face-id"


def get_state_dir(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser().resolve()
    env_val = os.environ.get("ROSHI_FACE_ID_STATE_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (get_service_root() / "state").resolve()


def get_vault_dir(vault_dir: Path | str | None = None) -> Path:
    if vault_dir is not None:
        return Path(vault_dir).expanduser().resolve()
    env_val = os.environ.get("ROSHI_FACE_ID_VAULT_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (get_service_root() / "vault").resolve()


def get_models_dir(models_dir: Path | str | None = None) -> Path:
    if models_dir is not None:
        return Path(models_dir).expanduser().resolve()
    env_val = os.environ.get("ROSHI_FACE_ID_MODELS_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (get_service_root() / "models").resolve()


def get_exports_dir(exports_dir: Path | str | None = None) -> Path:
    if exports_dir is not None:
        return Path(exports_dir).expanduser().resolve()
    env_val = os.environ.get("ROSHI_FACE_ID_EXPORTS_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (get_service_root() / "exports").resolve()


def get_logs_dir() -> Path:
    return (get_service_root() / "logs").resolve()


DEFAULT_PORT = int(os.environ.get("ROSHI_FACE_ID_PORT") or DEFAULT_DASHBOARD_PORT)
DEFAULT_MCP_PORT = int(os.environ.get("ROSHI_FACE_ID_MCP_PORT") or DEFAULT_MCP_HTTP_PORT)
DEFAULT_HOSTNAME = CANONICAL_HOSTNAME


def ensure_private_dir(path: Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(resolved, 0o700)
        except OSError:
            pass
    return resolved


def tighten_file_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def compute_safe_thread_cap(profile: str = "balanced") -> int:
    """Compute a responsive CPU thread cap (never saturating the host)."""
    cpus = max(1, os.cpu_count() or 4)
    p = (profile or "balanced").strip().lower()
    if p == "gentle":
        return max(1, min(2, cpus // 4))
    if p == "max":
        return max(2, min(8, int(cpus * 0.75)))
    return max(2, min(4, cpus // 2))


def apply_resource_caps(profile: str = "balanced") -> int:
    """Cap native OpenMP / BLAS / OpenCV / ONNX threads so face recognition stays feather-light."""
    cap = compute_safe_thread_cap(profile)
    cap_str = str(cap)
    for var in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "OPENCV_FOR_THREADS_NUM",
    ):
        os.environ.setdefault(var, cap_str)
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")
    os.environ.setdefault("KMP_BLOCKTIME", "0")
    try:
        import cv2  # type: ignore[import-not-found]

        cv2.setNumThreads(cap)
    except Exception:
        pass
    return cap


def load_engine_settings(state_dir: Path | str | None = None) -> dict[str, Any]:
    """Load persistent face recognition engine, threshold, and ecosystem settings."""
    path = get_state_dir(state_dir) / "engine_settings.json"
    defaults: dict[str, Any] = {
        "preferred_engine": "auto",  # auto | sface_onnx_v1 | geometric_hog_v1
        "match_threshold": 0.40,  # SFace cosine threshold (OpenCV SFace official default is 0.363; 0.40 is crisp & low-FP)
        "verify_threshold": 0.44,
        "ambiguity_margin": 0.04,
        "near_duplicate_threshold": 0.985,
        "min_face_size_px": 40,
        "min_quality_score": 0.25,
        "max_faces_per_frame": 16,
        "store_face_crops": True,
        "sync_shared_registry": True,
        "publish_agent_board_events": True,
        "resource_profile": "balanced",
        "default_camera_index": 0,
        "preview_mode": "overlay",  # overlay | landmarks_only | privacy_blur | raw
        "camera_fps": 6.0,
    }
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                defaults.update(raw)
        except Exception:
            pass
    return defaults


def save_engine_settings(updates: dict[str, Any], state_dir: Path | str | None = None) -> dict[str, Any]:
    """Persist updated engine settings atomically."""
    path = get_state_dir(state_dir) / "engine_settings.json"
    merged = load_engine_settings(state_dir)
    merged.update({k: v for k, v in updates.items() if v is not None})
    ensure_private_dir(path.parent)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return merged
