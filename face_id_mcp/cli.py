"""Standalone CLI for Roshi's Face ID MCP (`roshi-face-id-cli`).

Works across Antigravity, Hermes, OpenClaw, Codex, Claude Code, VS Code, and custom scripts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME
from .config import get_exports_dir
from .desktop_app import mark_app_install_state, open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .policy import load_policy, lock_policy, unlock_policy
from .process_identity import apply_current_process_identity
from .service import FaceIDService


def _print_json(obj: object) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="roshi-face-id-cli", description=f"{SERVICE_NAME} CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Inspect engine, models, vault stats, camera, and ecosystem links.")

    m_p = sub.add_parser("models", help="Check or download YuNet + SFace local ONNX models.")
    m_p.add_argument("action", choices=["status", "download"], default="status", nargs="?")

    e_p = sub.add_parser("enroll", help="Enroll a person from an image file or folder.")
    e_p.add_argument("--name", required=True, help="Person display name")
    e_p.add_argument("--image", default="", help="Path to portrait photo")
    e_p.add_argument("--folder", default="", help="Path to folder of portrait photos")
    e_p.add_argument("--webcam", action="store_true", help="Capture burst from webcam")
    e_p.add_argument("--burst", type=int, default=5, help="Webcam burst frames")
    e_p.add_argument("--role", default="", help="Optional role/title")
    e_p.add_argument("--app-id", default="cli", help="Calling app identifier")

    i_p = sub.add_parser("identify", help="Identify all faces in an image or webcam snapshot.")
    i_p.add_argument("--image", default="", help="Path to image")
    i_p.add_argument("--webcam", action="store_true", help="Capture frame from webcam")
    i_p.add_argument("--app-id", default="cli", help="Calling app identifier")
    i_p.add_argument("--threshold", type=float, default=None, help="Cosine match threshold")

    v_p = sub.add_parser("verify", help="Verify whether a face matches a specific person.")
    v_p.add_argument("--person", required=True, help="Person ID, slug, or name")
    v_p.add_argument("--image", default="", help="Path to image")
    v_p.add_argument("--webcam", action="store_true", help="Capture frame from webcam")
    v_p.add_argument("--app-id", default="cli", help="Calling app identifier")

    vid_p = sub.add_parser("identify-video", help="Identify people across a local video recording.")
    vid_p.add_argument("video", help="Path to video file")
    vid_p.add_argument("--fps", type=float, default=1.0, help="Sample FPS")

    pr_p = sub.add_parser("presence", help="Query live multi-person presence (drop-in Live Chat contract).")
    pr_p.add_argument("--probe", action="store_true", help="Grab one webcam frame if monitor isn't running")

    pe_p = sub.add_parser("persons", help="List or search enrolled people.")
    pe_p.add_argument("--query", default="", help="Optional FTS5 search query")
    pe_p.add_argument("--samples", action="store_true", help="Include face sample metadata")

    sub.add_parser("apps", help="List connected apps sharing this Face ID vault.")

    ex_p = sub.add_parser("export", help="Export portable faceprint JSON pack.")
    ex_p.add_argument("--out", default="", help="Output JSON path")

    im_p = sub.add_parser("import", help="Import portable faceprint JSON pack.")
    im_p.add_argument("path", help="Input JSON path")

    pol_p = sub.add_parser("policy", help="Inspect, lock, or unlock local privacy_policy.json.")
    pol_p.add_argument("action", choices=["status", "lock", "unlock"], default="status", nargs="?")

    h_p = sub.add_parser("hosting", help="Manage Studio daemon and Local-Only / Intranet hosting.")
    h_p.add_argument(
        "action",
        choices=["status", "start", "run", "enable-intranet", "disable-intranet", "rotate-token", "open-dashboard", "install-app"],
        default="status",
        nargs="?",
    )
    h_p.add_argument("--port", type=int, default=DEFAULT_DASHBOARD_PORT)
    h_p.add_argument("--host", default="", help="Override bind host")

    return p


def main(argv: list[str] | None = None) -> int:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    args = build_parser().parse_args(argv)

    if args.cmd == "hosting":
        act = args.action
        if act == "status":
            _print_json(get_hosting_status(port=args.port))
            return 0
        if act == "enable-intranet":
            _print_json(enable_intranet(port=args.port))
            return 0
        if act == "disable-intranet":
            _print_json(disable_intranet(port=args.port))
            return 0
        if act == "rotate-token":
            _print_json(rotate_token(port=args.port))
            return 0
        if act == "open-dashboard":
            _print_json(open_dashboard_window(port=args.port))
            return 0
        if act == "install-app":
            _print_json(mark_app_install_state(installed=True))
            return 0
        if act in ("start", "run"):
            from .dashboard import serve_dashboard

            serve_dashboard(port=args.port, host=args.host or None)
            return 0

    if args.cmd == "policy":
        if args.action == "lock":
            _print_json(lock_policy())
        elif args.action == "unlock":
            _print_json(unlock_policy())
        else:
            _print_json(load_policy())
        return 0

    svc = FaceIDService()

    if args.cmd == "doctor":
        _print_json(svc.doctor())
    elif args.cmd == "models":
        _print_json(svc.ensure_models() if args.action == "download" else svc.engine.get_status()["models"])
    elif args.cmd == "enroll":
        if args.folder:
            _print_json(svc.enroll_from_folder(folder_path=args.folder, display_name=args.name, role=args.role, app_id=args.app_id))
        elif args.webcam:
            _print_json(svc.enroll_from_webcam(display_name=args.name, role=args.role, app_id=args.app_id, burst_frames=args.burst))
        else:
            _print_json(svc.enroll_from_image(display_name=args.name, role=args.role, app_id=args.app_id, image_path=args.image))
    elif args.cmd == "identify":
        _print_json(svc.identify(image_path=args.image or None, use_webcam=args.webcam, app_id=args.app_id, threshold=args.threshold))
    elif args.cmd == "verify":
        _print_json(svc.verify(person_identifier=args.person, image_path=args.image or None, use_webcam=args.webcam, app_id=args.app_id))
    elif args.cmd == "identify-video":
        _print_json(svc.identify_video(video_path=args.video, sample_fps=args.fps))
    elif args.cmd == "presence":
        _print_json(svc.get_presence(probe_if_stopped=args.probe, app_id="cli"))
    elif args.cmd == "persons":
        _print_json({"persons": svc.vault.list_persons(query=args.query, include_samples=args.samples)})
    elif args.cmd == "apps":
        _print_json({"apps": svc.vault.list_connected_apps()})
    elif args.cmd == "export":
        out = Path(args.out) if args.out else (get_exports_dir() / "roshi_faceprints_pack.json")
        _print_json(svc.vault.export_faceprint_pack(output_path=out))
    elif args.cmd == "import":
        _print_json(svc.vault.import_faceprint_pack(input_path=args.path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
