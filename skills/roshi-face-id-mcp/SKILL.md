---
name: roshi-face-id-mcp
description: 100% local shared multi-person facial recognition MCP & deduplicated faceprint vault (OpenCV Zoo YuNet + SFace ONNX, ~0 MB VRAM, shared roshi.person_registry.v1 linked with Roshi Voice ID MCP, drop-in live presence/distance/gaze API, video timelines, Agent Board events, and Studio Dashboard at https://roshi.face-id.local/). Use when enrolling people once for all local apps, identifying multiple people in photos/webcam/videos, verifying a face, checking live webcam presence, or syncing faceprints with voiceprints.
---

# Roshi's Face ID MCP (`roshi-face-id-mcp`)

A 100% local, privacy-first **shared facial recognition engine and deduplicated faceprint registry** so every local app and Roshi MCP (`roshi-live-chat-mcp`, `roshi-visual-sentiment-mcp`, `roshi-google-meet-mcp`, `roshi-voice-id-mcp`, `roshi-emissary-mcp`, Hermes, OpenClaw, Codex, Claude Code, Antigravity, VS Code, and custom scripts) recognizes multiple people from **one canonical training set** without ever duplicating photos or embeddings.

## 1. Quick Orientation
- Call `face_id_doctor()` to check YuNet + SFace ONNX model readiness, deduplicated vault stats, live camera status, privacy policy, and sibling Roshi MCP links.
- Call `open_dashboard()` to open **Roshi's Face ID Studio** at `https://roshi.face-id.local/` (port `8818`, registered on-demand with `roshi-server-manager-mcp`).

## 2. Shared Multi-Person Enrollment (Enroll Once, Recognize Everywhere)
- **Live webcam 5-angle burst**: `enroll_face(display_name="Alex Rivera", role="Host", use_webcam=True, burst_frames=5, app_id="roshi-live-chat-mcp")`
- **Single portrait photo or base64**: `enroll_face(display_name="Alex Rivera", image_path="/path/to/photo.jpg", app_id="studio")`
- **Folder batch import**: `enroll_face(display_name="Alex Rivera", folder_path="/path/to/alex_photos/")`
- **Automatic Deduplication**: Identical SHA-256 images/crops and near-duplicate embeddings (`>= 0.985` cosine) are merged rather than duplicated, while recording every calling `app_id` in `source_apps`.
- **Sibling Voice ID Sync (`roshi.person_registry.v1`)**: Automatically shares canonical `person_id` (`per_<12hex>`) and `slug` with `roshi-voice-id-mcp` (`https://roshi.voice-id.local/`) via `<TWiN/Roshi-MCP>/shared/person_registry.json`.

## 3. Multi-Face Identification, Verification & Live Presence
- **Identify all faces in a photo or webcam frame**: `identify_faces(image_path=...)` or `identify_faces(use_webcam=True)` — detects and identifies every face in the scene simultaneously using hybrid quality-weighted centroid + best-prototype cosine matching (`roshi.identity.v1`).
- **1:1 Person Verification**: `verify_person(person_identifier="Alex Rivera", image_path=...)`
- **Live Presence & Distance Telemetry (Drop-in Live Chat API)**: `get_live_presence(action="status"|"start"|"stop"|"cameras")` or `GET https://roshi.face-id.local/api/v1/presence` returns `present`, `face_count`, `recognized_people`, `distance_estimate` (`close` | `desk` | `across_room` | `away`), `suggested_volume_pct`, and `gaze_on_screen`.
- **Video Appearance Timeline**: `identify_video(video_path="/path/to/recording.mp4", sample_fps=1.0)`

## 4. People Management, Privacy Policy & Hosting
- `manage_people(action="list"|"get"|"upsert"|"merge"|"delete_person"|"delete_sample"|"sync_shared"|"apps", ...)` (destructive actions default to `dry_run=True`).
- `export_or_import_faceprints(action="export"|"import", path=...)` for portable SHA-256 verified JSON faceprint packs.
- `manage_privacy_policy(action="get"|"update", ...)` respects CLI locks (`roshi-face-id-cli policy lock`).
- `manage_hosting(action="status"|"start"|"enable_intranet"|"disable_intranet"|"rotate_token")` defaults strictly to `local_only` (`127.0.0.1`) with opt-in Bearer + offline QR Intranet access.
