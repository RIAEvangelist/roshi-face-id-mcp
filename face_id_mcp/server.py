"""FastMCP server entrypoint for Roshi's Face ID MCP (`roshi-face-id-mcp`).

Exposes 100% local multi-person facial recognition, deduplicated enrollment, 1:1 verification,
live webcam presence/distance/gaze telemetry, video timeline scanning, shared person registry sync,
privacy policy control, Intranet hosting, and Studio Dashboard launch over standard MCP (`stdio`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME
from .config import get_exports_dir
from .desktop_app import open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .policy import PolicyLockedError, load_policy, save_policy
from .process_identity import apply_current_process_identity
from .roshi_ecosystem import ensure_service_started_via_server_manager
from .service import FaceIDService

mcp = FastMCP(SERVICE_NAME)
_SERVICE: FaceIDService | None = None


def _svc() -> FaceIDService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = FaceIDService()
    return _SERVICE


def _j(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False)


@mcp.tool()
def face_id_doctor() -> str:
    """Inspect Roshi's Face ID MCP health: ONNX engine (YuNet + SFace), local models, deduplicated vault stats, camera status, privacy policy, and sibling Roshi MCP links (`roshi-voice-id-mcp`, `roshi-live-chat-mcp`, `roshi-visual-sentiment-mcp`)."""
    return _j(_svc().doctor())


@mcp.tool()
def enroll_face(
    display_name: str,
    image_path: str = "",
    image_b64: str = "",
    use_webcam: bool = False,
    burst_frames: int = 5,
    folder_path: str = "",
    person_id: str = "",
    role: str = "",
    aliases: list[str] | None = None,
    entity_type: str = "human",
    tags: list[str] | None = None,
    notes: str = "",
    consent_status: str = "consented",
    app_id: str = "mcp_client",
    app_external_id: str = "",
    face_index: int = 0,
    camera_index: int | None = None,
) -> str:
    """Enroll a person into the shared deduplicated Face ID vault from a photo, base64 image, local folder, or multi-angle webcam burst.

    Automatically deduplicates identical SHA-256 images and near-duplicate embeddings across apps,
    and links with `<TWiN/Roshi-MCP>/shared/person_registry.json` (`roshi.person_registry.v1`) so
    `roshi-voice-id-mcp` and all connected apps share the exact same `person_id`.
    """
    svc = _svc()
    if folder_path:
        return _j(
            svc.enroll_from_folder(
                folder_path=folder_path,
                display_name=display_name,
                person_id=person_id,
                role=role,
                app_id=app_id,
            )
        )
    if use_webcam:
        return _j(
            svc.enroll_from_webcam(
                display_name=display_name,
                person_id=person_id,
                role=role,
                aliases=aliases,
                entity_type=entity_type,
                tags=tags,
                notes=notes,
                consent_status=consent_status,
                app_id=app_id,
                burst_frames=burst_frames,
                camera_index=camera_index,
            )
        )
    return _j(
        svc.enroll_from_image(
            display_name=display_name,
            person_id=person_id,
            role=role,
            aliases=aliases,
            entity_type=entity_type,
            tags=tags,
            notes=notes,
            consent_status=consent_status,
            app_id=app_id,
            app_external_id=app_external_id,
            image_path=image_path or None,
            image_b64=image_b64 or None,
            face_index=face_index,
        )
    )


@mcp.tool()
def identify_faces(
    image_path: str = "",
    image_b64: str = "",
    use_webcam: bool = False,
    camera_index: int | None = None,
    app_id: str = "mcp_client",
    candidate_person_ids: list[str] | None = None,
    threshold: float | None = None,
    max_faces: int = 16,
) -> str:
    """Detect and recognize ALL people present in a photo, base64 frame, or live webcam snapshot.

    Returns canonical `roshi.identity.v1` envelopes for every detected face (including `person_id`,
    `display_name`, `role`, `confidence`, `similarity`, bounding box, 5-pt landmarks, distance, and gaze).
    """
    return _j(
        _svc().identify(
            image_path=image_path or None,
            image_b64=image_b64 or None,
            use_webcam=use_webcam,
            camera_index=camera_index,
            app_id=app_id,
            candidate_person_ids=candidate_person_ids,
            threshold=threshold,
            max_faces=max_faces,
        )
    )


@mcp.tool()
def verify_person(
    person_identifier: str,
    image_path: str = "",
    image_b64: str = "",
    use_webcam: bool = False,
    camera_index: int | None = None,
    app_id: str = "mcp_client",
    threshold: float | None = None,
) -> str:
    """1:1 verification: check whether a face in a photo, base64 image, or live webcam belongs to a specific enrolled person (`person_id`, `slug`, or `display_name`)."""
    return _j(
        _svc().verify(
            person_identifier=person_identifier,
            image_path=image_path or None,
            image_b64=image_b64 or None,
            use_webcam=use_webcam,
            camera_index=camera_index,
            app_id=app_id,
            threshold=threshold,
        )
    )


@mcp.tool()
def get_live_presence(
    action: str = "status",
    probe_if_stopped: bool = True,
    camera_index: int | None = None,
    preview_mode: str = "",
    fps: float | None = None,
    app_id: str = "mcp_client",
) -> str:
    """Get or control live webcam multi-person presence (`status` | `start` | `stop` | `cameras`).

    Returns the drop-in `roshi.identity.v1` presence contract (`present`, `face_count`,
    `recognized_people`, `distance_estimate`, `suggested_volume_pct`, `gaze_on_screen`).
    """
    svc = _svc()
    act = (action or "status").strip().lower()
    if act == "start":
        return _j(svc.monitor.start(camera_index=camera_index, preview_mode=preview_mode or None, fps=fps))
    if act == "stop":
        return _j(svc.monitor.stop())
    if act == "cameras":
        return _j({"ok": True, "cameras": svc.list_available_cameras()})
    return _j(svc.get_presence(probe_if_stopped=probe_if_stopped, app_id=app_id))


@mcp.tool()
def identify_video(
    video_path: str,
    sample_fps: float = 1.0,
    max_frames: int = 240,
    app_id: str = "mcp_client",
    threshold: float | None = None,
) -> str:
    """Scan a local video recording and build a multi-person appearance timeline (`start_ms`..`end_ms`)."""
    return _j(
        _svc().identify_video(
            video_path=video_path,
            sample_fps=sample_fps,
            max_frames=max_frames,
            app_id=app_id,
            threshold=threshold,
        )
    )


@mcp.tool()
def manage_people(
    action: str = "list",
    identifier: str = "",
    query: str = "",
    display_name: str = "",
    role: str = "",
    aliases: list[str] | None = None,
    entity_type: str = "",
    tags: list[str] | None = None,
    notes: str = "",
    consent_status: str = "",
    app_id: str = "",
    app_external_id: str = "",
    target_identifier: str = "",
    sample_id: str = "",
    include_samples: bool = False,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Manage enrolled people across all connected apps (`list` | `get` | `upsert` | `merge` | `delete_person` | `delete_sample` | `sync_shared` | `apps`).

    Destructive actions (`delete_person`, `delete_sample`, `merge`) default to `dry_run=True` preview;
    pass `dry_run=False, confirm=True` after confirmation.
    """
    svc = _svc()
    act = (action or "list").strip().lower()
    if act == "list":
        return _j({"ok": True, "persons": svc.vault.list_persons(query=query, include_samples=include_samples)})
    if act == "get":
        p = svc.vault.get_person(identifier, include_samples=True)
        return _j({"ok": bool(p), "person": p})
    if act == "upsert":
        p = svc.vault.upsert_person(
            person_id=identifier,
            display_name=display_name,
            role=role,
            aliases=aliases,
            entity_type=entity_type or "human",
            tags=tags,
            notes=notes,
            consent_status=consent_status or "consented",
            app_id=app_id,
            app_external_id=app_external_id,
        )
        return _j({"ok": True, "person": p})
    if act == "sync_shared":
        return _j({"ok": True, **svc.vault.sync_from_shared_registry()})
    if act == "apps":
        return _j({"ok": True, "apps": svc.vault.list_connected_apps()})
    if act == "merge":
        src = svc.vault.get_person(identifier, include_samples=False)
        tgt = svc.vault.get_person(target_identifier, include_samples=False)
        if dry_run or not confirm:
            return _j(
                {
                    "dry_run": True,
                    "action": "merge",
                    "source": src,
                    "target": tgt,
                    "note": "Re-run with dry_run=False and confirm=True to execute merge.",
                }
            )
        return _j(svc.vault.merge_people(source_identifier=identifier, target_identifier=target_identifier))
    if act == "delete_person":
        p = svc.vault.get_person(identifier, include_samples=False)
        if dry_run or not confirm:
            return _j(
                {
                    "dry_run": True,
                    "action": "delete_person",
                    "person": p,
                    "note": "Re-run with dry_run=False and confirm=True to delete this person and their faceprints.",
                }
            )
        return _j(svc.vault.delete_person(identifier))
    if act == "delete_sample":
        if dry_run or not confirm:
            return _j(
                {
                    "dry_run": True,
                    "action": "delete_sample",
                    "sample_id": sample_id,
                    "note": "Re-run with dry_run=False and confirm=True to remove this face sample.",
                }
            )
        return _j(svc.vault.delete_sample(sample_id))
    return _j({"ok": False, "error": f"Unknown action: {action}"})


@mcp.tool()
def export_or_import_faceprints(
    action: str = "export",
    path: str = "",
    include_embeddings: bool = True,
) -> str:
    """Export or import portable SHA-256 verified `roshi.faceid_pack.v1` JSON faceprint packs across machines."""
    svc = _svc()
    act = (action or "export").strip().lower()
    if act == "export":
        out_path = Path(path) if path else (get_exports_dir() / "roshi_faceprints_pack.json")
        return _j(svc.vault.export_faceprint_pack(output_path=out_path, include_embeddings=include_embeddings))
    if act == "import":
        if not path:
            return _j({"ok": False, "error": "Provide `path` to a roshi.faceid_pack.v1 JSON file."})
        return _j(svc.vault.import_faceprint_pack(input_path=path))
    return _j({"ok": False, "error": f"Unknown action: {action}"})


@mcp.tool()
def manage_privacy_policy(
    action: str = "get",
    auto_start_camera: bool | None = None,
    store_face_crops: bool | None = None,
    require_consent_to_identify: bool | None = None,
    blocked_person_ids: list[str] | None = None,
    blocked_app_ids: list[str] | None = None,
) -> str:
    """Inspect or update the local biometric privacy policy (`privacy_policy.json`). Respects CLI locks (`PolicyLockedError`)."""
    svc = _svc()
    if (action or "get").strip().lower() == "get":
        return _j({"ok": True, "policy": load_policy(svc.state_dir)})
    try:
        updated = save_policy(
            {
                "auto_start_camera": auto_start_camera,
                "store_face_crops": store_face_crops,
                "require_consent_to_identify": require_consent_to_identify,
                "blocked_person_ids": blocked_person_ids,
                "blocked_app_ids": blocked_app_ids,
            },
            state_dir=svc.state_dir,
        )
        return _j({"ok": True, "policy": updated})
    except PolicyLockedError as exc:
        return _j({"ok": False, "error": "PolicyLockedError", "message": str(exc)})


@mcp.tool()
def manage_hosting(
    action: str = "status",
    require_auth: bool = True,
    port: int = DEFAULT_DASHBOARD_PORT,
) -> str:
    """Manage local-only / opt-in Intranet (LAN) hosting and Studio daemon lifecycle (`status` | `start` | `enable_intranet` | `disable_intranet` | `rotate_token`)."""
    act = (action or "status").strip().lower()
    if act == "start":
        return _j(ensure_service_started_via_server_manager(port=port))
    if act == "enable_intranet":
        return _j(enable_intranet(require_auth=require_auth, port=port))
    if act == "disable_intranet":
        return _j(disable_intranet(port=port))
    if act == "rotate_token":
        return _j(rotate_token(port=port))
    return _j(get_hosting_status(port=port))


@mcp.tool()
def open_dashboard(port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Start Roshi's Face ID Studio daemon if needed and open `https://roshi.face-id.local/` as a native desktop app window."""
    return _j(open_dashboard_window(port=port))


def main() -> int:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
