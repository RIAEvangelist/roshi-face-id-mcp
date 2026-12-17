"""Canonical `roshi.identity.v1` facial recognition & live presence envelope schema.

Aligned 1:1 with sibling `roshi-voice-id-mcp` (`https://roshi.voice-id.local/`, port 8817)
and drop-in `roshi-live-chat-mcp` (`https://roshi.livechat.local/`, port 8814) `/api/v1/presence` contract.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from . import IDENTITY_SCHEMA_VERSION, SERVICE_ID

ENTITY_TYPES: tuple[str, ...] = ("human", "ai_agent", "system", "character", "unknown")
CONSENT_STATUSES: tuple[str, ...] = ("consented", "implied_public", "restricted", "revoked")
MATCH_DECISIONS: tuple[str, ...] = ("matched", "ambiguous", "unknown", "no_face", "low_quality")
DISTANCE_ESTIMATES: tuple[str, ...] = ("close", "desk", "across_room", "away")


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def normalize_entity_type(raw: str | None) -> str:
    val = str(raw or "human").strip().lower().replace("-", "_").replace(" ", "_")
    if val in ("ai", "agent", "bot", "assistant", "ai_agent", "ai_avatar"):
        return "ai_agent"
    if val in ENTITY_TYPES:
        return val
    return "human"


def normalize_consent_status(raw: str | None) -> str:
    val = str(raw or "consented").strip().lower().replace("-", "_").replace(" ", "_")
    if val in CONSENT_STATUSES:
        return val
    return "consented"


def similarity_to_confidence(similarity: float, threshold: float, margin: float = 0.0) -> float:
    """Convert cosine similarity + threshold + second-best margin into calibrated confidence [0, 1]."""
    sim = clamp(similarity, -1.0, 1.0)
    thr = clamp(threshold, 0.1, 0.99)
    if sim >= thr:
        base = 0.62 + 0.35 * ((sim - thr) / max(1e-6, 1.0 - thr))
    else:
        base = 0.52 * max(0.0, (sim + 0.15) / max(1e-6, thr + 0.15))
    margin_bonus = clamp(margin * 0.45, -0.08, 0.08)
    return round(clamp(base + margin_bonus, 0.0, 0.999), 4)


def estimate_distance_and_volume(face_height_ratio: float | None) -> tuple[str, int]:
    """Estimate viewer distance and comfortable AI speech volume % from normalized face height.

    Matches `roshi-live-chat-mcp`'s expected distance bands:
      - `close`       (>= 0.36 of frame height) -> suggested_volume_pct = 38
      - `desk`        (0.16 .. 0.36)            -> suggested_volume_pct = 55
      - `across_room` (0.04 .. 0.16)            -> suggested_volume_pct = 82
      - `away`        (no face / < 0.04)        -> suggested_volume_pct = 70
    """
    if face_height_ratio is None or face_height_ratio < 0.04:
        return "away", 70
    if face_height_ratio >= 0.36:
        return "close", 38
    if face_height_ratio >= 0.16:
        return "desk", 55
    return "across_room", 82


def build_identity_envelope(
    *,
    decision: str,
    engine_id: str,
    embedding_dim: int,
    threshold: float,
    candidates: list[dict[str, Any]],
    face_signals: dict[str, Any],
    app_id: str = "",
    session_id: str = "",
    source_sha256: str = "",
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical `roshi.identity.v1` facial recognition envelope."""
    best = candidates[0] if candidates else None
    margin = 0.0
    if len(candidates) >= 2:
        margin = round(float(candidates[0].get("similarity", 0.0)) - float(candidates[1].get("similarity", 0.0)), 4)
    elif best is not None:
        margin = round(float(best.get("similarity", 0.0)) - float(threshold), 4)

    matched = best is not None and decision == "matched"
    return {
        "schema_version": IDENTITY_SCHEMA_VERSION,
        "modality": "face",
        "source": SERVICE_ID,
        "timestamp_utc": timestamp_utc or utc_now_iso(),
        "decision": decision if decision in MATCH_DECISIONS else "unknown",
        "person_id": best["person_id"] if matched else "",
        "slug": best.get("slug", "") if matched else "",
        "display_name": best["display_name"] if matched else "",
        "role": best.get("role", "") if matched else "",
        "entity_type": best.get("entity_type", "human") if matched else "unknown",
        "similarity": round(float(best.get("similarity", 0.0)), 4) if best else 0.0,
        "confidence": round(float(best.get("confidence", 0.0)), 4) if best else 0.0,
        "threshold": round(float(threshold), 4),
        "margin": margin,
        "engine_id": str(engine_id),
        "embedding_dim": int(embedding_dim),
        "app_id": str(app_id or ""),
        "session_id": str(session_id or ""),
        "source_sha256": str(source_sha256 or ""),
        "app_links": dict(best.get("app_links") or {}) if matched else {},
        "candidates": candidates,
        "modality_signals": face_signals,
        "disclosure": (
            "Probabilistic local facial recognition for multi-app attribution and presence telemetry — "
            "not a forensic legal identification or sole high-security biometric gate."
        ),
    }


def build_presence_payload(
    *,
    faces: list[dict[str, Any]],
    camera_active: bool,
    engine_id: str,
    timestamp_utc: str | None = None,
    camera_index: int = 0,
    preview_mode: str = "overlay",
) -> dict[str, Any]:
    """Construct the drop-in `/api/v1/presence` JSON contract consumed by `roshi-live-chat-mcp` & sibling apps."""
    recognized_people: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    unknown_count = 0
    max_height_ratio = 0.0
    any_gaze = False

    for face in faces:
        sig = face.get("modality_signals") or {}
        h_ratio = float(sig.get("face_height_ratio") or 0.0)
        if h_ratio > max_height_ratio:
            max_height_ratio = h_ratio
        if bool(sig.get("gaze_on_screen")):
            any_gaze = True

        if face.get("decision") == "matched" and face.get("person_id"):
            pid = str(face["person_id"])
            if pid not in seen_ids:
                seen_ids.add(pid)
                recognized_people.append(
                    {
                        "person_id": pid,
                        "slug": str(face.get("slug") or ""),
                        "display_name": str(face.get("display_name") or ""),
                        "role": str(face.get("role") or ""),
                        "confidence": round(float(face.get("confidence") or 0.0), 4),
                        "similarity": round(float(face.get("similarity") or 0.0), 4),
                        "bbox": sig.get("bbox_norm") or [],
                        "gaze_on_screen": bool(sig.get("gaze_on_screen")),
                        "app_links": dict(face.get("app_links") or {}),
                    }
                )
        else:
            unknown_count += 1

    face_count = len(faces)
    distance_estimate, suggested_volume = estimate_distance_and_volume(max_height_ratio if face_count > 0 else None)

    return {
        "ok": True,
        "schema_version": IDENTITY_SCHEMA_VERSION,
        "source": SERVICE_ID,
        "present": face_count > 0,
        "face_count": face_count,
        "recognized_people": recognized_people,
        "unknown_face_count": unknown_count,
        "distance_estimate": distance_estimate,
        "suggested_volume_pct": suggested_volume,
        "gaze_on_screen": any_gaze if face_count > 0 else False,
        "camera_active": bool(camera_active),
        "camera_index": int(camera_index),
        "preview_mode": str(preview_mode),
        "engine_id": str(engine_id),
        "timestamp_utc": timestamp_utc or utc_now_iso(),
    }
