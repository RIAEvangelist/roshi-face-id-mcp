<!-- mcp-name: io.github.RIAEvangelist/roshi-face-id-mcp -->
<p align="center">
  <a href="site/index.html">
    <img src="assets/roshi-face-id-mcp-header.png" alt="Roshi's Face ID MCP Sanctuary Header" width="100%" />
  </a>
</p>

<h1 align="center">Roshi's Face ID MCP</h1>

<p align="center">
  <strong>100% Local Shared Multi-Person Facial Recognition MCP &amp; Deduplicated Faceprint Vault</strong><br/>
  Enroll each person once and let <strong>Live Chat</strong>, <strong>Visual Sentiment</strong>, <strong>Google Meet</strong>, <strong>Voice ID</strong>, <strong>Hermes</strong>, <strong>OpenClaw</strong>, <strong>Antigravity</strong>, <strong>Codex</strong>, <strong>Claude Code</strong>, and any local app recognize multiple people simultaneously — ~0 MB GPU VRAM, zero duplicated training sets.
</p>

<p align="center">
  <a href="site/index.html"><strong>Documentation Source</strong></a> ·
  <a href="site/architecture.html">Architecture</a> ·
  <a href="site/tools.html">MCP Tools &amp; REST API</a> ·
  <a href="site/privacy.html">Privacy &amp; Consent</a> ·
  <a href="https://roshi.thewizardnexus.com/"><strong>Roshi MCP Storefront</strong></a> ·
  <a href="https://thewizardnexus.com/"><strong>TWiN Hub</strong></a> ·
  <a href="https://github.com/RIAEvangelist/roshi-face-id-mcp"><strong>GitHub Repository</strong></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.1.0-d4a853?style=flat-square" alt="Version 0.1.0" />
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-38bdf8?style=flat-square" alt="Python >=3.10" />
  <img src="https://img.shields.io/badge/MCP-stdio%20%2B%20REST%20%2B%20SSE-d4a853?style=flat-square" alt="MCP + REST + SSE" />
  <img src="https://img.shields.io/badge/hosts-Hermes%20%7C%20OpenClaw%20%7C%20Antigravity%20%7C%20Codex%20%7C%20Claude%20%7C%20VS%20Code-38bdf8?style=flat-square" alt="Multi-AI Hosts" />
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-1e293b?style=flat-square" alt="Windows | macOS | Linux" />
  <img src="https://img.shields.io/badge/license-MIT-34d399?style=flat-square" alt="MIT License" />
</p>

<p align="center">
  <strong>Registries &amp; Ecosystem:</strong>
  <a href="https://github.com/RIAEvangelist/roshi-face-id-mcp">GitHub</a> ·
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-face-id-mcp">Glama Directory</a> ·
  <a href="site/index.html">Documentation Source (site/)</a>
</p>

> **100% Local-First Notice:** Roshi's Face ID MCP is designed to be **installed and run locally on your own machine, device, or private server** — never a cloud SaaS. All face embeddings, aligned crops, and ONNX weights stay strictly on hardware you control (`~0 MB VRAM` on CPU). Optional Intranet (LAN) access is opt-in only with mandatory Bearer token authentication.

---

## Why Roshi's Face ID MCP?

Multiple apps shouldn't each ask you to upload the same training photos over and over or maintain conflicting lists of people. **Roshi's Face ID MCP** (`https://roshi.face-id.local/`, port `8818`) acts as one **canonical, deduplicated local facial recognition hub**:

- **Enroll Once, Recognize Everywhere**: Enroll multiple people via a 5-angle webcam burst, portrait photos, or local folder. Every connected app (`roshi-live-chat-mcp`, `roshi-visual-sentiment-mcp`, `roshi-google-meet-mcp`, `Hermes`, `OpenClaw`, `Codex`, `Claude Code`, `Antigravity`, custom scripts) queries the exact same local SQLite FTS5 vault.
- **Content-Addressed Deduplication**: Exact SHA-256 photo/crop matching **plus** near-duplicate embedding filtering (`>= 0.985` cosine) ensure identical or redundant frames across apps are never duplicated — while tracking which apps share each sample.
- **Twin Identity Sync with Roshi's Voice ID MCP**: Atomically shares `<TWiN/Roshi-MCP>/shared/person_registry.json` (`roshi.person_registry.v1`) with sibling **`roshi-voice-id-mcp`** (`https://roshi.voice-id.local/`, port `8817`) so a person's faceprints and voiceprints automatically share the exact same `person_id` (`per_<12hex>`).
- **Multi-Face & Live Presence Telemetry**: Detects and identifies **multiple different people** simultaneously in photos, live webcam streams, or video timelines — and exposes a drop-in `GET https://roshi.face-id.local/api/v1/presence` contract (`present`, `face_count`, `recognized_people`, `distance_estimate`, `suggested_volume_pct`, `gaze_on_screen`) pre-wired for `roshi-live-chat-mcp`.
- **Fast Open-Source Local ONNX (~0 MB VRAM)**: Powered by official OpenCV Zoo **YuNet** (`face_detection_yunet_2023mar.onnx`, MIT, 232 KB) + **SFace** (`face_recognition_sface_2021dec.onnx`, Apache-2.0, 38.7 MB) with hybrid quality-weighted centroid + best-prototype cosine matching, plus a zero-download deterministic geometric fallback for air-gapped testing.
- **Zen Studio Dashboard**: 3-column resizable & minimizable Studio (`https://roshi.face-id.local/`) with **Theater Mode (`T`)**, **Immersive Fullscreen (`F`)**, live MJPEG preview modes (`Overlay`, `Landmarks Only`, `Privacy Blur`, `Raw`), animated Zen Mokugyo loader, and offline LAN QR sharing.

## Quick Start

### 1. Run via Zero-Config Bootstrap (Hermes, OpenClaw, Antigravity, Codex, Claude Code, VS Code)
```json
{
  "mcpServers": {
    "roshi-face-id-mcp": {
      "command": "python",
      "args": ["bootstrap_mcp.py"],
      "cwd": "/path/to/roshi-face-id-mcp"
    }
  }
}
```

### 2. Standalone CLI
```bash
# Check engine, models, vault, and sibling links
roshi-face-id-cli doctor

# Download official YuNet + SFace ONNX models (~39 MB total)
roshi-face-id-cli models download

# Enroll a person (5-angle webcam burst, single photo, or folder)
roshi-face-id-cli enroll --name "Alex Rivera" --role "Host" --webcam --burst 5
roshi-face-id-cli enroll --name "Sam Chen" --image ./sam.jpg

# Identify everyone in a group photo or live webcam frame
roshi-face-id-cli identify --image ./team_photo.jpg
roshi-face-id-cli identify --webcam

# Start the Studio Dashboard (https://roshi.face-id.local/)
roshi-face-id-cli hosting start
```

### 3. Shared REST API for Any Local App
```bash
# Drop-in live presence & multi-person recognition
curl https://roshi.face-id.local/api/v1/presence?probe=1

# Identify all faces in an image from any local app
curl -X POST https://roshi.face-id.local/api/v1/identify \
  -H "Content-Type: application/json" \
  -d '{"image_path": "/path/to/frame.jpg", "app_id": "my-local-app"}'
```

## Storage & Privacy
All private state, SQLite FTS5 vaults, aligned crops, ONNX weights, and exports are stored strictly outside source repositories under the unified OS-native TWiN/Roshi root:
- **Windows:** `%LOCALAPPDATA%\TWiN\Roshi-MCP\face-id\`
- **macOS:** `~/Library/Application Support/TWiN/Roshi-MCP/face-id/`
- **Linux:** `${XDG_DATA_HOME:-~/.local/share}/TWiN/Roshi-MCP/face-id/`

Shared twin registry: `<TWiN/Roshi-MCP>/shared/person_registry.json`.

## Accessibility & Internationalization (WAI-ARIA 1.2 + 10 Locales)

- **WAI-ARIA 1.2 & Keyboard Ergonomics:** Semantic landmarks, skip-to-content navigation, accessible labels and live status regions across [`site/`](site/index.html), [`face_id_mcp/dashboard.py`](face_id_mcp/dashboard.py), and [`face_id_mcp/lan_share.py`](face_id_mcp/lan_share.py).
- **10 Languages with RTL Support (`Intl.Locale`):** Browser auto-detection and switcher support for `en`, `es`, `zh`, `hi`, `ar` (RTL `dir="rtl"`), `pt`, `fr`, `ja`, `de`, and `ko`.

## The Wizard Nexus (TWiN) & Roshi Ecosystem

- **TWiN Hub & Architecture:** [thewizardnexus.com](https://thewizardnexus.com/) · [Technology Overview](https://thewizardnexus.com/technology.html)
- **Roshi MCP Storefront:** [roshi.thewizardnexus.com](https://roshi.thewizardnexus.com/) (a la carte & suite bundles)
- **Connected TWiN Platforms:** [PreCrisis AI](https://precrisis.ai/) · [Redress](https://redress.thewizardnexus.com/) · [Sentinel](https://sentinel.thewizardnexus.com/)

## License
MIT License — see [LICENSE](LICENSE). © RIAEvangelist (Roshi)
