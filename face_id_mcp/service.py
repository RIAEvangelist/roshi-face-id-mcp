"""High-level orchestration service for Roshi's Face ID MCP.

Wires together `FaceRecognitionEngine`, `FaceIDVault`, `LiveFaceMonitor`,
SSE event broadcasting, video timeline scanning, folder batch enrollment,
and sibling Agent Board (`identity.face.*`) event publishing.
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Any

from . import CANONICAL_URL, SERVICE_ID, SERVICE_NAME, __version__
from .config import get_exports_dir, get_models_dir, get_shared_dir, get_state_dir, get_vault_dir, load_engine_settings, save_engine_settings
from .face_engine import FaceRecognitionEngine, LiveFaceMonitor, decode_image_input, encode_jpeg, list_cameras
from .models import ensure_all_local_models, get_models_status
from .policy import load_policy
from .roshi_ecosystem import get_ecosystem_status, publish_agent_board_event
from .schema import build_presence_payload, utc_now_iso
from .vault import FaceIDVault

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


class SSEBroker:
    """Lightweight fan-out pub/sub broker for `/api/v1/events` SSE clients."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: list[queue.Queue[dict[str, Any]]] = []

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        msg = {"event": event_type, "data": data, "timestamp_utc": utc_now_iso()}
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    pass


class FaceIDService:
    """Unified singleton-friendly service facade shared by MCP tools, HTTP daemon, and CLI."""

    def __init__(
        self,
        *,
        vault_dir: Path | str | None = None,
        state_dir: Path | str | None = None,
        models_dir: Path | str | None = None,
        shared_dir: Path | str | None = None,
        auto_download_models: bool = True,
        preferred_engine: str | None = None,
    ) -> None:
        self.state_dir = get_state_dir(state_dir)
        self.vault_dir = get_vault_dir(vault_dir)
        self.models_dir = get_models_dir(models_dir)
        self.shared_dir = Path(shared_dir).expanduser().resolve() if shared_dir else get_shared_dir()
        settings = load_engine_settings(self.state_dir)
        self.vault = FaceIDVault(vault_dir=self.vault_dir, state_dir=self.state_dir, shared_dir=self.shared_dir)
        self.engine = FaceRecognitionEngine(
            models_dir=self.models_dir,
            preferred_engine=preferred_engine or str(settings.get("preferred_engine") or "auto"),
            auto_download=auto_download_models,
            resource_profile=str(settings.get("resource_profile") or "balanced"),
        )
        self.events = SSEBroker()
        self.monitor = LiveFaceMonitor(
            engine=self.engine,
            identify_frame_fn=self._identify_live_frame,
            on_presence_event=self._on_presence_change,
        )
        # Sync any people enrolled first in sibling `roshi-voice-id-mcp`
        try:
            self.vault.sync_from_shared_registry()
        except Exception:
            pass

    def _identify_live_frame(self, bgr: Any, app_id: str) -> dict[str, Any]:
        return self.vault.identify_bgr(
            bgr,
            engine=self.engine,
            app_id=app_id,
            record_event=False,
        )

    def _on_presence_change(self, presence: dict[str, Any]) -> None:
        self.events.publish("presence", presence)
        settings = load_engine_settings(self.state_dir)
        if not settings.get("publish_agent_board_events", True):
            return
        names = [p["display_name"] for p in presence.get("recognized_people") or []]
        if names:
            publish_agent_board_event(
                subject=f"Face presence: {', '.join(names)}",
                body=(
                    f"Recognized {', '.join(names)} via live webcam "
                    f"(distance={presence.get('distance_estimate')}, gaze={presence.get('gaze_on_screen')})."
                ),
                topic="identity.face.presence",
                channel_name="identity",
                metadata=presence,
            )

    def doctor(self) -> dict[str, Any]:
        return {
            "ok": True,
            "service_id": SERVICE_ID,
            "service_name": SERVICE_NAME,
            "version": __version__,
            "canonical_url": f"{CANONICAL_URL}/",
            "storage": {
                "state_dir": str(self.state_dir),
                "vault_dir": str(self.vault_dir),
                "models_dir": str(self.models_dir),
                "shared_dir": str(self.shared_dir),
                "exports_dir": str(get_exports_dir()),
            },
            "engine": self.engine.get_status(),
            "vault": self.vault.get_stats(),
            "camera": self.monitor.get_status(),
            "policy": load_policy(self.state_dir),
            "settings": load_engine_settings(self.state_dir),
            "ecosystem": get_ecosystem_status(),
        }

    def enroll_from_image(
        self,
        *,
        display_name: str = "",
        person_id: str = "",
        slug: str = "",
        role: str = "",
        aliases: list[str] | None = None,
        entity_type: str = "human",
        tags: list[str] | None = None,
        notes: str = "",
        consent_status: str = "consented",
        app_id: str = "studio",
        app_external_id: str = "",
        source_label: str = "",
        image_path: str | Path | None = None,
        image_b64: str | None = None,
        image_bytes: bytes | None = None,
        face_index: int = 0,
        allow_whole_image_fallback: bool = False,
        force_keep: bool = False,
    ) -> dict[str, Any]:
        """Enroll a face from an image path, base64 payload, or raw bytes with automatic deduplication."""
        bgr, src_sha = decode_image_input(image_path=image_path, image_b64=image_b64, image_bytes=image_bytes)
        faces = self.engine.extract_faces(
            bgr,
            max_faces=16,
            allow_whole_image_fallback=allow_whole_image_fallback,
        )
        if not faces:
            return {
                "ok": False,
                "enrolled": False,
                "error": "No face detected in the provided image.",
                "face_count": 0,
                "engine_id": self.engine.engine_id,
            }
        idx = max(0, min(len(faces) - 1, int(face_index)))
        chosen = faces[idx]

        person = self.vault.upsert_person(
            display_name=display_name,
            person_id=person_id,
            slug=slug,
            aliases=aliases,
            role=role,
            entity_type=entity_type,
            tags=tags,
            notes=notes,
            consent_status=consent_status,
            app_id=app_id,
            app_external_id=app_external_id,
        )
        res = self.vault.enroll_extracted_face(
            person=person,
            extracted_face=chosen,
            source_sha256=src_sha,
            app_id=app_id,
            source_label=source_label or (Path(image_path).name if image_path else "image"),
            source_path=str(image_path or ""),
            force_keep=force_keep,
        )
        updated_person = self.vault.get_person(person["person_id"], include_samples=True)
        out = {
            "ok": True,
            **res,
            "faces_detected_in_image": len(faces),
            "selected_face_index": idx,
            "person": updated_person,
        }
        self.events.publish("enrolled", {"person_id": person["person_id"], "display_name": person["display_name"], **res})
        if res.get("enrolled") and load_engine_settings(self.state_dir).get("publish_agent_board_events", True):
            publish_agent_board_event(
                subject=f"Enrolled face sample for {person['display_name']}",
                body=f"Added deduplicated faceprint sample ({res.get('sample_id')}) for {person['display_name']} via {app_id}.",
                topic="identity.face.enrolled",
                channel_name="identity",
                metadata={"person_id": person["person_id"], "sample_id": res.get("sample_id"), "app_id": app_id},
            )
        return out

    def enroll_from_webcam(
        self,
        *,
        display_name: str = "",
        person_id: str = "",
        slug: str = "",
        role: str = "",
        aliases: list[str] | None = None,
        entity_type: str = "human",
        tags: list[str] | None = None,
        notes: str = "",
        consent_status: str = "consented",
        app_id: str = "studio_webcam",
        burst_frames: int = 5,
        interval_sec: float = 0.35,
        camera_index: int | None = None,
    ) -> dict[str, Any]:
        """Capture a multi-frame burst from the local webcam and enroll distinct quality angles."""
        frames = self.monitor.capture_burst(count=burst_frames, interval_sec=interval_sec, camera_index=camera_index)
        if not frames:
            return {"ok": False, "enrolled": False, "error": "Could not capture webcam frames."}

        person = self.vault.upsert_person(
            display_name=display_name,
            person_id=person_id,
            slug=slug,
            aliases=aliases,
            role=role,
            entity_type=entity_type,
            tags=tags,
            notes=notes,
            consent_status=consent_status,
            app_id=app_id,
        )
        enrolled_count = 0
        dedup_count = 0
        no_face_count = 0
        details: list[dict[str, Any]] = []

        for i, frame in enumerate(frames):
            faces = self.engine.extract_faces(frame, max_faces=4)
            if not faces:
                no_face_count += 1
                continue
            chosen = faces[0]  # Largest / clearest foreground face
            raw_jpg = encode_jpeg(frame, quality=85)
            import hashlib

            sha = hashlib.sha256(raw_jpg).hexdigest()
            res = self.vault.enroll_extracted_face(
                person=person,
                extracted_face=chosen,
                source_sha256=sha,
                app_id=app_id,
                source_label=f"webcam_burst_{i + 1}",
            )
            details.append(res)
            if res.get("enrolled"):
                enrolled_count += 1
            elif res.get("deduplicated"):
                dedup_count += 1

        updated = self.vault.get_person(person["person_id"], include_samples=True)
        self.events.publish(
            "enrolled",
            {"person_id": person["person_id"], "display_name": person["display_name"], "enrolled_count": enrolled_count},
        )
        return {
            "ok": True,
            "person": updated,
            "frames_captured": len(frames),
            "samples_enrolled": enrolled_count,
            "samples_deduplicated": dedup_count,
            "frames_without_face": no_face_count,
            "details": details,
        }

    def enroll_from_folder(
        self,
        *,
        folder_path: str | Path,
        display_name: str = "",
        person_id: str = "",
        role: str = "",
        app_id: str = "folder_import",
        max_images: int = 50,
    ) -> dict[str, Any]:
        """Batch-enroll all portrait photos in a local folder for one person with automatic deduplication."""
        folder = Path(folder_path).expanduser().resolve()
        if not folder.is_dir():
            raise FileNotFoundError(f"Folder not found: {folder}")
        name = display_name.strip() or folder.name
        files = sorted([p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS])[: max(1, int(max_images))]
        enrolled = 0
        deduped = 0
        skipped = 0
        person_ref = person_id
        for img_path in files:
            r = self.enroll_from_image(
                display_name=name,
                person_id=person_ref,
                role=role,
                app_id=app_id,
                image_path=img_path,
                source_label=img_path.name,
            )
            if r.get("person"):
                person_ref = r["person"]["person_id"]
            if r.get("enrolled"):
                enrolled += 1
            elif r.get("deduplicated"):
                deduped += 1
            else:
                skipped += 1
        return {
            "ok": True,
            "folder": str(folder),
            "files_scanned": len(files),
            "samples_enrolled": enrolled,
            "samples_deduplicated": deduped,
            "files_skipped": skipped,
            "person": self.vault.get_person(person_ref, include_samples=True) if person_ref else None,
        }

    def identify(
        self,
        *,
        image_path: str | Path | None = None,
        image_b64: str | None = None,
        image_bytes: bytes | None = None,
        use_webcam: bool = False,
        camera_index: int | None = None,
        app_id: str = "studio",
        session_id: str = "",
        candidate_person_ids: list[str] | None = None,
        threshold: float | None = None,
        max_faces: int = 16,
        allow_whole_image_fallback: bool = False,
    ) -> dict[str, Any]:
        """Identify ALL faces in an image, base64 buffer, or live webcam snapshot."""
        if use_webcam:
            bgr = self.monitor.grab_single_frame(camera_index=camera_index)
            src_sha = ""
        else:
            bgr, src_sha = decode_image_input(image_path=image_path, image_b64=image_b64, image_bytes=image_bytes)

        res = self.vault.identify_bgr(
            bgr,
            engine=self.engine,
            source_sha256=src_sha,
            app_id=app_id,
            session_id=session_id,
            candidate_person_ids=candidate_person_ids,
            threshold=threshold,
            max_faces=max_faces,
            allow_whole_image_fallback=allow_whole_image_fallback,
            record_event=True,
        )
        self.events.publish("identified", res)
        return res

    def verify(
        self,
        *,
        person_identifier: str,
        image_path: str | Path | None = None,
        image_b64: str | None = None,
        image_bytes: bytes | None = None,
        use_webcam: bool = False,
        camera_index: int | None = None,
        app_id: str = "studio",
        threshold: float | None = None,
        allow_whole_image_fallback: bool = False,
    ) -> dict[str, Any]:
        """1:1 face verification against a specific enrolled person."""
        if use_webcam:
            bgr = self.monitor.grab_single_frame(camera_index=camera_index)
            src_sha = ""
        else:
            bgr, src_sha = decode_image_input(image_path=image_path, image_b64=image_b64, image_bytes=image_bytes)
        return self.vault.verify_person(
            bgr=bgr,
            person_identifier=person_identifier,
            engine=self.engine,
            source_sha256=src_sha,
            app_id=app_id,
            threshold=threshold,
            allow_whole_image_fallback=allow_whole_image_fallback,
        )

    def identify_video(
        self,
        *,
        video_path: str | Path,
        sample_fps: float = 1.0,
        max_frames: int = 240,
        app_id: str = "video_scan",
        threshold: float | None = None,
    ) -> dict[str, Any]:
        """Scan a local video file and produce a multi-person appearance timeline (`start_ms`..`end_ms`)."""
        import cv2  # type: ignore[import-not-found]

        vp = Path(video_path).expanduser().resolve()
        if not vp.is_file():
            raise FileNotFoundError(f"Video file not found: {vp}")

        cap = cv2.VideoCapture(str(vp))
        if not cap.isOpened():
            raise RuntimeError(f"Unable to open video file: {vp}")

        try:
            native_fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            step = max(1, int(round(native_fps / max(0.1, float(sample_fps)))))
            timeline: list[dict[str, Any]] = []
            person_appearances: dict[str, dict[str, Any]] = {}
            sampled = 0
            frame_idx = 0

            while sampled < max(1, int(max_frames)):
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                if frame_idx % step == 0:
                    ts_ms = int(round((frame_idx / max(1.0, native_fps)) * 1000.0))
                    res = self.vault.identify_bgr(
                        frame,
                        engine=self.engine,
                        app_id=app_id,
                        threshold=threshold,
                        record_event=False,
                    )
                    sampled += 1
                    names_now = res.get("recognized_people") or []
                    if names_now or res.get("face_count", 0) > 0:
                        timeline.append(
                            {
                                "timestamp_ms": ts_ms,
                                "face_count": res["face_count"],
                                "recognized_people": names_now,
                                "unknown_count": res["unknown_count"],
                            }
                        )
                        for p in names_now:
                            pid = p["person_id"]
                            agg = person_appearances.setdefault(
                                pid,
                                {
                                    "person_id": pid,
                                    "display_name": p["display_name"],
                                    "role": p.get("role", ""),
                                    "frames_seen": 0,
                                    "first_seen_ms": ts_ms,
                                    "last_seen_ms": ts_ms,
                                    "peak_confidence": 0.0,
                                },
                            )
                            agg["frames_seen"] += 1
                            agg["last_seen_ms"] = ts_ms
                            agg["peak_confidence"] = max(agg["peak_confidence"], float(p.get("confidence") or 0.0))
                frame_idx += 1

            return {
                "ok": True,
                "video_path": str(vp),
                "native_fps": round(native_fps, 2),
                "total_frames": total_frames,
                "frames_sampled": sampled,
                "unique_people_recognized": len(person_appearances),
                "people_summary": sorted(person_appearances.values(), key=lambda x: x["frames_seen"], reverse=True),
                "timeline": timeline,
                "engine_id": self.engine.engine_id,
            }
        finally:
            cap.release()

    def get_presence(self, *, probe_if_stopped: bool = False, app_id: str = "") -> dict[str, Any]:
        """Return live presence payload matching `roshi-live-chat-mcp`'s drop-in `/api/v1/presence` contract."""
        if app_id:
            with self.vault._lock, self.vault._connect() as con:
                self.vault._record_app_usage(con, app_id, "presence_count")
        return self.monitor.get_latest_presence(probe_if_stopped=probe_if_stopped)

    def list_available_cameras(self) -> list[dict[str, Any]]:
        return list_cameras()

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        saved = save_engine_settings(updates, self.state_dir)
        if "preview_mode" in updates or "camera_fps" in updates or "default_camera_index" in updates:
            self.monitor.set_config(
                preview_mode=updates.get("preview_mode"),
                fps=updates.get("camera_fps"),
                camera_index=updates.get("default_camera_index"),
            )
        return saved

    def ensure_models(self) -> dict[str, Any]:
        res = ensure_all_local_models(self.models_dir)
        self.engine._active_engine_id = "uninitialized"
        self.engine._ensure_loaded()
        return {"ok": True, "downloads": res, "status": get_models_status(self.models_dir), "active_engine": self.engine.engine_id}
