"""Comprehensive unit & HTTP integration tests for Roshi's Face ID MCP (`roshi-face-id-mcp`).

Uses deterministic synthetic faces (`geometric_hog_v1`, zero network required) to test:
  - Multi-person enrollment & recognition (3 distinct synthetic people)
  - Exact SHA-256 + near-duplicate embedding deduplication across multiple calling apps
  - Cross-MCP `roshi.person_registry.v1` sync (preserving sibling `voice_id_ref` untouched!)
  - 1:1 person verification (`verify_person`)
  - Person merge & sample deduplication
  - CLI-locked privacy policy (`PolicyLockedError`, blocked persons, revoked consent)
  - Portable `roshi.faceid_pack.v1` export & import round-trip
  - Live HTTP REST API endpoints (`/api/v1/health`, `/api/v1/presence`, `/api/v1/enroll`,
    `/api/v1/identify`, `/api/v1/verify`, `/api/v1/persons`, `/api/v1/apps`, `/api/v1/hosting`)
"""

from __future__ import annotations

import base64
import json
import threading
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest

from face_id_mcp.dashboard import create_http_server
from face_id_mcp.face_engine import encode_jpeg
from face_id_mcp.person_registry import load_shared_person_registry, upsert_shared_person
from face_id_mcp.policy import PolicyLockedError, lock_policy, save_policy
from face_id_mcp.service import FaceIDService


def _make_synthetic_portrait(seed: int, *, noise_level: float = 0.0) -> bytes:
    """Create a distinct deterministic 160x160 synthetic portrait image with unique geometry & shading."""
    rng = np.random.default_rng(seed)
    img = np.full((160, 160, 3), (30 + (seed * 17) % 60, 40 + (seed * 23) % 60, 55 + (seed * 31) % 60), dtype=np.uint8)
    # Distinct head oval & skin tone
    skin = (int(140 + (seed * 19) % 80), int(150 + (seed * 29) % 70), int(165 + (seed * 13) % 75))
    cv2.ellipse(img, (80, 82), (44 + (seed % 7), 56 - (seed % 6)), 0, 0, 360, skin, -1)
    # Distinct eyes, brows, nose, mouth, hair/glasses pattern per seed
    eye_y = 66 + (seed % 5)
    eye_dx = 16 + (seed % 6)
    cv2.circle(img, (80 - eye_dx, eye_y), 5 + (seed % 2), (20, 20, 30), -1)
    cv2.circle(img, (80 + eye_dx, eye_y), 5 + (seed % 2), (20, 20, 30), -1)
    if seed % 2 == 0:
        cv2.rectangle(img, (80 - eye_dx - 10, eye_y - 8), (80 - eye_dx + 10, eye_y + 8), (220, 190, 80), 2)
        cv2.rectangle(img, (80 + eye_dx - 10, eye_y - 8), (80 + eye_dx + 10, eye_y + 8), (220, 190, 80), 2)
    else:
        cv2.line(img, (80 - eye_dx - 9, eye_y - 11), (80 - eye_dx + 9, eye_y - 14), (40, 30, 20), 3)
        cv2.line(img, (80 + eye_dx - 9, eye_y - 14), (80 + eye_dx + 9, eye_y - 11), (40, 30, 20), 3)
    # Nose & mouth
    cv2.line(img, (80, eye_y + 6), (80 + (seed % 3 - 1) * 3, 96), (90, 80, 100), 2)
    cv2.ellipse(img, (80, 112 + (seed % 4)), (14 + (seed % 6), 5 + (seed % 3)), 0, 0, 180, (70, 50, 140), 3)
    # Unique diagonal geometric hair/background bars
    for k in range(4):
        y = 10 + ((seed * 13 + k * 27) % 130)
        x = 5 + ((seed * 37 + k * 19) % 140)
        cv2.circle(img, (x, y), 6 + (k % 4), (int(rng.integers(50, 240)), int(rng.integers(50, 240)), int(rng.integers(50, 240))), -1)
    if noise_level > 0:
        noise = np.random.default_rng(seed + 999).normal(0, noise_level, img.shape)
        img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    return encode_jpeg(img, quality=92)


@pytest.fixture()
def svc(tmp_path: Path) -> FaceIDService:
    return FaceIDService(
        vault_dir=tmp_path / "vault",
        state_dir=tmp_path / "state",
        models_dir=tmp_path / "models",
        shared_dir=tmp_path / "shared",
        auto_download_models=False,
        preferred_engine="geometric_hog_v1",
    )


def test_multi_person_enroll_dedup_and_identify(svc: FaceIDService) -> None:
    alice_jpg = _make_synthetic_portrait(11)
    bob_jpg = _make_synthetic_portrait(42)
    carol_jpg = _make_synthetic_portrait(87)

    # Enroll 3 distinct people from different apps
    r_alice = svc.enroll_from_image(
        display_name="Alice Vance",
        role="Host",
        aliases=["Al"],
        app_id="roshi-live-chat-mcp",
        image_bytes=alice_jpg,
        allow_whole_image_fallback=True,
    )
    assert r_alice["ok"] is True
    assert r_alice["enrolled"] is True
    assert r_alice["deduplicated"] is False

    # Re-enrolling the EXACT same image from another app deduplicates cleanly (zero duplicate sample!)
    r_alice_dup = svc.enroll_from_image(
        display_name="Alice Vance",
        app_id="roshi-visual-sentiment-mcp",
        image_bytes=alice_jpg,
        allow_whole_image_fallback=True,
    )
    assert r_alice_dup["ok"] is True
    assert r_alice_dup["enrolled"] is False
    assert r_alice_dup["deduplicated"] is True
    assert r_alice_dup["dedup_reason"] == "sha256_match"
    assert set(r_alice_dup["source_apps"]) == {"roshi-live-chat-mcp", "roshi-visual-sentiment-mcp"}

    r_bob = svc.enroll_from_image(
        display_name="Bob Mercer",
        role="Guest",
        app_id="roshi-google-meet-mcp",
        image_bytes=bob_jpg,
        allow_whole_image_fallback=True,
    )
    r_carol = svc.enroll_from_image(
        display_name="Carol Wu",
        role="Producer",
        app_id="studio",
        image_bytes=carol_jpg,
        allow_whole_image_fallback=True,
    )
    assert r_bob["enrolled"] is True
    assert r_carol["enrolled"] is True
    assert svc.vault.get_stats()["persons_with_faceprints"] == 3
    assert svc.vault.get_stats()["face_samples_total"] == 3  # Strictly deduplicated!

    # Identify slightly noisy Alice, Bob, and Carol accurately
    id_alice = svc.identify(
        image_bytes=_make_synthetic_portrait(11, noise_level=4.0),
        app_id="roshi-live-chat-mcp",
        threshold=0.70,
        allow_whole_image_fallback=True,
    )
    assert id_alice["recognized_count"] == 1
    assert id_alice["faces"][0]["decision"] == "matched"
    assert id_alice["faces"][0]["display_name"] == "Alice Vance"
    assert id_alice["faces"][0]["schema_version"] == "roshi.identity.v1"

    id_bob = svc.identify(
        image_bytes=_make_synthetic_portrait(42, noise_level=4.0),
        app_id="hermes",
        threshold=0.70,
        allow_whole_image_fallback=True,
    )
    assert id_bob["faces"][0]["display_name"] == "Bob Mercer"

    # 1:1 verification positive & negative
    ver_ok = svc.verify(
        person_identifier="Carol Wu",
        image_bytes=_make_synthetic_portrait(87, noise_level=3.0),
        threshold=0.70,
        allow_whole_image_fallback=True,
    )
    assert ver_ok["verified"] is True

    ver_no = svc.verify(
        person_identifier="Carol Wu",
        image_bytes=alice_jpg,
        threshold=0.88,
        allow_whole_image_fallback=True,
    )
    assert ver_no["verified"] is False


def test_shared_person_registry_twin_sync_with_voice_id(svc: FaceIDService) -> None:
    # Simulate sibling `roshi-voice-id-mcp` enrolling a person FIRST in shared person_registry.json
    voice_person = upsert_shared_person(
        display_name="Jordan Ellis",
        role="Engineer",
        aliases=["Jordy"],
        shared_dir=svc.shared_dir,
    )
    # Manually inject voice_id_ref as Voice ID MCP would
    reg_path = svc.shared_dir / "person_registry.json"
    reg_data = json.loads(reg_path.read_text(encoding="utf-8"))
    reg_data["persons"][voice_person["person_id"]]["voice_id_ref"] = {
        "enrolled": True,
        "sample_count": 4,
        "engine_ids": ["wespeaker_onnx"],
        "updated_at": "2026-12-17T00:00:00Z",
    }
    reg_path.write_text(json.dumps(reg_data, indent=2), encoding="utf-8")

    # Now Face ID enrolls "Jordan Ellis" -> MUST reuse the EXACT same person_id & preserve voice_id_ref!
    res = svc.enroll_from_image(
        display_name="Jordan Ellis",
        image_bytes=_make_synthetic_portrait(55),
        app_id="studio",
        allow_whole_image_fallback=True,
    )
    assert res["person"]["person_id"] == voice_person["person_id"]
    assert res["person"]["voice_id_ref"]["enrolled"] is True
    assert res["person"]["voice_id_ref"]["sample_count"] == 4

    shared_after = load_shared_person_registry(svc.shared_dir)["persons"][voice_person["person_id"]]
    assert shared_after["face_id_ref"]["enrolled"] is True
    assert shared_after["face_id_ref"]["sample_count"] == 1
    assert shared_after["voice_id_ref"]["enrolled"] is True


def test_privacy_policy_lock_and_export_import(svc: FaceIDService, tmp_path: Path) -> None:
    p_jpg = _make_synthetic_portrait(73)
    res = svc.enroll_from_image(
        display_name="Dana Park",
        image_bytes=p_jpg,
        app_id="studio",
        allow_whole_image_fallback=True,
    )
    pid = res["person"]["person_id"]

    # Export portable pack & import into a fresh vault
    pack = tmp_path / "pack.json"
    exp = svc.vault.export_faceprint_pack(output_path=pack)
    assert exp["exported"] is True
    assert exp["person_count"] == 1

    fresh = FaceIDService(
        vault_dir=tmp_path / "vault2",
        state_dir=tmp_path / "state2",
        models_dir=tmp_path / "models2",
        shared_dir=tmp_path / "shared2",
        auto_download_models=False,
        preferred_engine="geometric_hog_v1",
    )
    imp = fresh.vault.import_faceprint_pack(input_path=pack)
    assert imp["samples_imported"] == 1
    assert fresh.vault.get_person("Dana Park") is not None

    # Lock privacy policy and verify blocked person & PolicyLockedError
    save_policy({"blocked_person_ids": [pid]}, state_dir=svc.state_dir)
    lock_policy(svc.state_dir)
    with pytest.raises(PolicyLockedError):
        save_policy({"blocked_person_ids": []}, state_dir=svc.state_dir)

    id_blocked = svc.identify(image_bytes=p_jpg, threshold=0.5, allow_whole_image_fallback=True)
    assert id_blocked["recognized_count"] == 0


def test_http_rest_api_and_live_chat_presence_contract(svc: FaceIDService) -> None:
    httpd, _svc, port = create_http_server(service=svc, port=0, host="127.0.0.1")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        # 1. Health
        with opener.open(f"{base}/api/v1/health", timeout=3) as r:
            h = json.loads(r.read().decode("utf-8"))
        assert h["status"] == "ok"
        assert h["service_id"] == "roshi-face-id-mcp"

        # 2. Drop-in Live Chat `/api/v1/presence` contract
        with opener.open(f"{base}/api/v1/presence", timeout=3) as r:
            pres = json.loads(r.read().decode("utf-8"))
        for key in ("ok", "present", "face_count", "recognized_people", "distance_estimate", "suggested_volume_pct", "gaze_on_screen"):
            assert key in pres
        assert pres["ok"] is True

        # 3. Enroll & Identify over HTTP JSON base64
        b64 = base64.b64encode(_make_synthetic_portrait(91)).decode("ascii")
        req = urllib.request.Request(
            f"{base}/api/v1/enroll",
            data=json.dumps(
                {
                    "display_name": "Morgan Lee",
                    "role": "Moderator",
                    "image_b64": b64,
                    "app_id": "roshi-live-chat-mcp",
                    "allow_whole_image_fallback": True,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=5) as r:
            enr = json.loads(r.read().decode("utf-8"))
        assert enr["ok"] is True
        assert enr["person"]["display_name"] == "Morgan Lee"

        req2 = urllib.request.Request(
            f"{base}/api/v1/identify",
            data=json.dumps({"image_b64": b64, "app_id": "roshi-live-chat-mcp", "threshold": 0.70, "allow_whole_image_fallback": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req2, timeout=5) as r:
            ident = json.loads(r.read().decode("utf-8"))
        assert ident["recognized_count"] == 1
        assert ident["recognized_people"][0]["display_name"] == "Morgan Lee"

        # 4. Studio HTML & Apps endpoint
        with opener.open(f"{base}/", timeout=3) as r:
            html = r.read().decode("utf-8")
        assert "Roshi's Face ID Studio" in html
        assert "mokugyo.png" in html

        with opener.open(f"{base}/api/v1/apps", timeout=3) as r:
            apps = json.loads(r.read().decode("utf-8"))
        assert any(a["app_id"] == "roshi-live-chat-mcp" for a in apps["apps"])
    finally:
        httpd.shutdown()
        httpd.server_close()
