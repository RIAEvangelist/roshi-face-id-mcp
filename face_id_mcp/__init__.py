"""Roshi's Face ID MCP — 100% Local Shared Multi-Person Facial Recognition & Deduplicated Faceprint Registry.

Provides one canonical, 100% local faceprint vault so multiple apps and Roshi MCPs
(`roshi-live-chat-mcp`, `roshi-visual-sentiment-mcp`, `roshi-google-meet-mcp`,
`roshi-voice-id-mcp`, `roshi-emissary-mcp`, Arcane OS apps, Hermes, OpenClaw, Codex,
Claude Code, Antigravity, and custom scripts) can recognize multiple people from a single
deduplicated local training set without ever duplicating enrollment photos or embeddings.
"""

from __future__ import annotations

__version__ = "0.1.0"

SERVICE_ID = "roshi-face-id-mcp"
SERVICE_NAME = "Roshi's Face ID MCP"
SERVICE_BLURB = (
    "100% local shared multi-person facial recognition, content-addressed faceprint "
    "deduplication, live webcam presence/distance/gaze telemetry, and cross-app identity vault."
)
LOCAL_HOSTNAME = "roshi.face-id.local"
CANONICAL_HOSTNAME = LOCAL_HOSTNAME
DEFAULT_PORT = 8818
DEFAULT_DASHBOARD_PORT = DEFAULT_PORT
DEFAULT_MCP_HTTP_PORT = 8828
CANONICAL_URL = f"https://{LOCAL_HOSTNAME}"
IDENTITY_SCHEMA_VERSION = "roshi.identity.v1"
PERSON_REGISTRY_SCHEMA_VERSION = "roshi.person_registry.v1"
