"""CLI-lockable local privacy & biometric consent policy for Roshi's Face ID MCP.

Policy file lives outside source repositories at `<TWiN/Roshi-MCP>/face-id/state/privacy_policy.json`.
Once locked via CLI (`roshi-face-id-cli policy lock`), MCP tool calls cannot weaken or bypass
ignored persons, consent rules, or crop-storage preferences (`PolicyLockedError`).
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

from .config import ensure_private_dir, get_state_dir, tighten_file_permissions


class PolicyLockedError(PermissionError):
    """Raised when an MCP/API caller attempts to modify a CLI-locked privacy policy."""


def get_policy_path(state_dir: Path | str | None = None) -> Path:
    return get_state_dir(state_dir) / "privacy_policy.json"


def default_policy() -> dict[str, Any]:
    return {
        "locked": False,
        "locked_at": "",
        "auto_start_camera": True,
        "require_explicit_camera_start": False,
        "store_face_crops": True,
        "require_consent_to_identify": True,
        "blocked_person_ids": [],
        "blocked_app_ids": [],
        "retention_days_events": 90,
        "updated_at": "",
    }


def load_policy(state_dir: Path | str | None = None) -> dict[str, Any]:
    path = get_policy_path(state_dir)
    pol = default_policy()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                pol.update(raw)
        except Exception:
            pass
    return pol


def save_policy(
    updates: dict[str, Any],
    *,
    state_dir: Path | str | None = None,
    allow_unlock: bool = False,
) -> dict[str, Any]:
    path = get_policy_path(state_dir)
    cur = load_policy(state_dir)
    if cur.get("locked") and not allow_unlock:
        raise PolicyLockedError(
            "Privacy policy is CLI-locked (`privacy_policy.json`). "
            "Unlock explicitly via CLI (`roshi-face-id-cli policy unlock`) if you intend to change it."
        )
    merged = dict(cur)
    for k, v in updates.items():
        if v is not None:
            merged[k] = v
    merged["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    ensure_private_dir(path.parent)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tighten_file_permissions(tmp)
    os.replace(tmp, path)
    tighten_file_permissions(path)
    return merged


def lock_policy(state_dir: Path | str | None = None) -> dict[str, Any]:
    return save_policy(
        {"locked": True, "locked_at": dt.datetime.now(dt.timezone.utc).isoformat()},
        state_dir=state_dir,
        allow_unlock=True,
    )


def unlock_policy(state_dir: Path | str | None = None) -> dict[str, Any]:
    return save_policy({"locked": False, "locked_at": ""}, state_dir=state_dir, allow_unlock=True)


def is_person_blocked(person_id: str, state_dir: Path | str | None = None) -> bool:
    pol = load_policy(state_dir)
    return str(person_id) in set(pol.get("blocked_person_ids") or [])


def is_app_blocked(app_id: str, state_dir: Path | str | None = None) -> bool:
    if not app_id:
        return False
    pol = load_policy(state_dir)
    return str(app_id).strip().lower() in {str(x).strip().lower() for x in (pol.get("blocked_app_ids") or [])}
