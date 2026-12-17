"""Local HTTP/SSE Studio Dashboard & Shared Multi-App REST API for Roshi's Face ID MCP.

Serves on canonical URL `https://roshi.face-id.local/` (internal loopback port `8818`) via
Roshi Server Manager (`https://roshi.servers.local/`). Supports opt-in Intranet (LAN) access
with offline QR pairing, single-label mDNS, Bearer/HttpOnly cookie sessions (`lan_share.py`),
PWA manifest/SW, live MJPEG multi-face preview, SSE event stream, and a 3-column resizable /
minimizable / Theater / Fullscreen Zen Studio UI with the animated Mokugyo & Mallet loader.
"""

from __future__ import annotations

import datetime as dt
import json
import mimetypes
import os
import queue
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import CANONICAL_HOSTNAME, CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, __version__
from .config import get_exports_dir, get_state_dir, load_engine_settings
from .desktop_app import (
    SERVICE_WORKER_JS,
    build_web_manifest,
    get_app_install_status,
    mark_app_install_state,
    open_dashboard_window,
)
from .hosting import (
    TOKEN_ENV_VAR,
    authorize_request,
    disable_intranet,
    enable_intranet,
    get_hosting_status,
    is_loopback_request,
    load_hosting_config,
    rotate_token,
)
from .lan_share import bind_http_server_with_fallback, wrap_handler_with_lan_share
from .policy import PolicyLockedError, load_policy, save_policy
from .roshi_ecosystem import register_with_server_manager
from .service import FaceIDService

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

STUDIO_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Roshi's Face ID Studio</title>
<link rel="icon" type="image/png" href="/assets/logo.png">
<link rel="manifest" href="/manifest.webmanifest">
<meta name="theme-color" content="#08101c">
<style>
:root {
  --bg: #08101c;
  --bg-2: #0d1728;
  --panel: #101d32;
  --panel-2: #152540;
  --border: rgba(212, 168, 83, 0.22);
  --border-cyan: rgba(56, 189, 248, 0.28);
  --gold: #d4a853;
  --gold-bright: #f3cc7a;
  --cyan: #38bdf8;
  --cyan-soft: rgba(56, 189, 248, 0.14);
  --gold-soft: rgba(212, 168, 83, 0.14);
  --green: #34d399;
  --red: #f87171;
  --text: #eef3fb;
  --muted: #8ea2c2;
  --left-w: 300px;
  --right-w: 340px;
  --topbar-h: 58px;
}
* { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0; height: 100%; overflow: hidden;
  background: radial-gradient(circle at 20% -10%, rgba(56,189,248,0.10), transparent 42%),
              radial-gradient(circle at 85% 0%, rgba(212,168,83,0.09), transparent 38%), var(--bg);
  color: var(--text);
  font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
  font-size: 13.5px;
}
button, input, select, textarea { font: inherit; color: inherit; }
button {
  background: var(--panel-2); border: 1px solid var(--border); color: var(--text);
  border-radius: 8px; padding: 6px 11px; cursor: pointer; transition: .16s ease;
  display: inline-flex; align-items: center; gap: 6px; font-weight: 500;
}
button:hover { border-color: var(--gold); background: rgba(212,168,83,0.14); }
button.primary {
  background: linear-gradient(135deg, #d4a853, #b58632); color: #08101c; border-color: #f3cc7a; font-weight: 700;
}
button.primary:hover { filter: brightness(1.08); }
button.cyan {
  background: rgba(56,189,248,0.15); border-color: var(--border-cyan); color: #bae6fd;
}
button.cyan:hover { background: rgba(56,189,248,0.24); border-color: var(--cyan); }
button.danger { background: rgba(248,113,113,0.12); border-color: rgba(248,113,113,0.35); color: #fecaca; }
button.danger:hover { background: rgba(248,113,113,0.22); }
button.active { border-color: var(--cyan); background: var(--cyan-soft); color: #e0f2fe; }
button.icon-btn { padding: 5px 8px; font-size: 12px; }
input, select, textarea {
  background: #0a1322; border: 1px solid rgba(142,162,194,0.25); border-radius: 8px; padding: 7px 10px;
}
input:focus, select:focus, textarea:focus { outline: none; border-color: var(--cyan); }

/* Top Bar */
.topbar {
  height: var(--topbar-h); display: flex; align-items: center; justify-content: space-between;
  padding: 0 14px; border-bottom: 1px solid var(--border);
  background: rgba(8,16,28,0.92); backdrop-filter: blur(12px); gap: 10px;
}
.brand { display: flex; align-items: center; gap: 10px; min-width: 0; }
.brand img { width: 34px; height: 34px; object-fit: contain; flex-shrink: 0; }
.brand-title { font-weight: 700; font-size: 15px; color: var(--gold-bright); letter-spacing: 0.2px; white-space: nowrap; }
.brand-sub { font-size: 11px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.top-controls { display: flex; align-items: center; gap: 7px; flex-wrap: nowrap; }
.pill {
  padding: 4px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 600;
  border: 1px solid var(--border); background: var(--panel); display: inline-flex; align-items: center; gap: 5px;
}
.pill.ok { border-color: rgba(52,211,153,0.45); color: #a7f3d0; background: rgba(52,211,153,0.1); }
.pill.cyan { border-color: var(--border-cyan); color: #bae6fd; background: var(--cyan-soft); }
.pill.gold { border-color: var(--border); color: var(--gold-bright); background: var(--gold-soft); }
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); display: inline-block; }
.dot.live { background: var(--green); box-shadow: 0 0 8px var(--green); }

/* 3-Column Studio Shell */
.studio-shell {
  display: flex; height: calc(100vh - var(--topbar-h)); width: 100vw; overflow: hidden; position: relative;
}
.rail {
  background: rgba(13,23,40,0.92); display: flex; flex-direction: column; overflow: hidden;
  transition: width 0.14s ease, min-width 0.14s ease;
}
.rail-left { width: var(--left-w); min-width: 210px; max-width: 480px; border-right: 1px solid var(--border); }
.rail-right { width: var(--right-w); min-width: 240px; max-width: 520px; border-left: 1px solid var(--border); }
.rail.collapsed { width: 0 !important; min-width: 0 !important; border: none; overflow: hidden; }
.splitter {
  width: 5px; cursor: col-resize; background: transparent; transition: background 0.15s; flex-shrink: 0; z-index: 5;
}
.splitter:hover, .splitter.dragging { background: rgba(56,189,248,0.45); }
.splitter.hidden { display: none; }
.stage {
  flex: 1; min-width: 0; display: flex; flex-direction: column; overflow: hidden; background: rgba(8,16,28,0.55);
}

/* Theater & Immersive Fullscreen */
body.theater-mode .rail-left, body.theater-mode .rail-right, body.theater-mode .splitter {
  display: none !important;
}
.exit-immersive-btn {
  display: none; position: fixed; top: 12px; right: 14px; z-index: 90;
  background: rgba(8,16,28,0.92); border: 1px solid var(--gold); color: var(--gold-bright);
  box-shadow: 0 8px 24px rgba(0,0,0,0.45);
}
body.immersive-mode .topbar { display: none; }
body.immersive-mode .studio-shell { height: 100vh; }
body.immersive-mode .exit-immersive-btn { display: inline-flex; }

.pane-hdr {
  padding: 10px 12px; border-bottom: 1px solid rgba(255,255,255,0.06);
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
}
.pane-hdr h3 { margin: 0; font-size: 12.5px; text-transform: uppercase; letter-spacing: 0.7px; color: var(--gold); }
.pane-body { flex: 1; overflow-y: auto; padding: 10px 12px; }

/* Roster Cards */
.person-card {
  display: flex; align-items: center; gap: 10px; padding: 9px; border-radius: 10px;
  border: 1px solid rgba(255,255,255,0.06); background: rgba(16,29,50,0.72);
  margin-bottom: 8px; cursor: pointer; transition: .15s;
}
.person-card:hover { border-color: var(--border-cyan); background: rgba(21,37,64,0.9); }
.person-card.selected { border-color: var(--gold); background: rgba(212,168,83,0.12); }
.avatar {
  width: 44px; height: 44px; border-radius: 10px; object-fit: cover; flex-shrink: 0;
  background: #0a1322; border: 1px solid var(--border); display: flex; align-items: center; justify-content: center;
  font-weight: 700; color: var(--gold-bright); font-size: 16px;
}
.p-meta { min-width: 0; flex: 1; }
.p-name { font-weight: 600; font-size: 13.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.p-sub { font-size: 11.5px; color: var(--muted); display: flex; align-items: center; gap: 6px; margin-top: 2px; flex-wrap: wrap; }
.badge {
  font-size: 10px; padding: 1px 6px; border-radius: 999px; font-weight: 600;
  background: rgba(56,189,248,0.14); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.28);
}
.badge.gold { background: var(--gold-soft); color: var(--gold-bright); border-color: var(--border); }
.badge.green { background: rgba(52,211,153,0.14); color: #6ee7b7; border-color: rgba(52,211,153,0.3); }

/* Center Stage */
.stage-toolbar {
  padding: 9px 14px; border-bottom: 1px solid rgba(255,255,255,0.06);
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.stage-viewport {
  flex: 1; min-height: 0; display: flex; flex-direction: column; padding: 12px 14px; gap: 10px; overflow-y: auto;
}
.cam-box {
  position: relative; flex: 1; min-height: 290px; border-radius: 14px; overflow: hidden;
  border: 1px solid var(--border); background: #050a14;
  display: flex; align-items: center; justify-content: center;
}
.cam-box img.feed { width: 100%; height: 100%; object-fit: contain; display: block; }
.cam-empty { text-align: center; padding: 28px; max-width: 440px; }
.cam-empty img { width: 78px; height: 78px; margin-bottom: 10px; }
.telemetry-bar {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px;
}
.metric {
  background: var(--panel); border: 1px solid rgba(255,255,255,0.07); border-radius: 10px; padding: 9px 11px;
}
.metric-lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px; }
.metric-val { font-size: 15px; font-weight: 700; margin-top: 3px; color: var(--gold-bright); }

.dropzone {
  border: 1.5px dashed rgba(56,189,248,0.38); border-radius: 12px; padding: 12px 14px;
  background: rgba(16,29,50,0.55); display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
}
.dropzone.dragover { border-color: var(--gold-bright); background: rgba(212,168,83,0.12); }

/* Right Inspector Tabs */
.tabs { display: flex; border-bottom: 1px solid rgba(255,255,255,0.07); padding: 0 8px; gap: 4px; }
.tab {
  background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
  padding: 9px 10px; color: var(--muted); font-size: 12.5px; font-weight: 600;
}
.tab.active { color: var(--gold-bright); border-bottom-color: var(--gold); background: transparent; }
.sample-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 8px; }
.sample-tile {
  position: relative; border-radius: 9px; overflow: hidden; border: 1px solid var(--border); background: #070d19;
}
.sample-tile img { width: 100%; aspect-ratio: 1; object-fit: cover; display: block; }
.sample-tile .s-foot {
  font-size: 10px; padding: 3px 5px; display: flex; justify-content: space-between; align-items: center;
  background: rgba(8,16,28,0.92); color: var(--muted);
}
.sample-del {
  position: absolute; top: 4px; right: 4px; width: 20px; height: 20px; padding: 0; justify-content: center;
  border-radius: 50%; background: rgba(8,16,28,0.82); border: 1px solid rgba(248,113,113,0.5); color: #fca5a5; font-size: 11px;
}

.card {
  background: var(--panel); border: 1px solid rgba(255,255,255,0.07); border-radius: 10px; padding: 11px; margin-bottom: 10px;
}
.card h4 { margin: 0 0 8px 0; font-size: 12.5px; color: var(--gold); }
.field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.field label { font-size: 11.5px; color: var(--muted); }
.row { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }

/* Zen Mokugyo & Mallet Loader */
.mokugyo-overlay {
  display: none; position: fixed; inset: 0; z-index: 120;
  background: rgba(8,16,28,0.74); backdrop-filter: blur(6px);
  align-items: center; justify-content: center;
}
.mokugyo-overlay.show { display: flex; }
.mokugyo-card {
  background: var(--panel); border: 1px solid var(--gold); border-radius: 16px; padding: 24px 32px;
  text-align: center; box-shadow: 0 18px 48px rgba(0,0,0,0.6); min-width: 280px;
}
.mokugyo-stage {
  position: relative; width: 112px; height: 96px; margin: 0 auto 12px;
}
.mokugyo-drum {
  position: absolute; left: 10px; bottom: 4px; width: 78px; height: 78px; object-fit: contain;
  animation: mokugyoPulse 1.15s ease-in-out infinite;
}
.mokugyo-mallet {
  position: absolute; right: 2px; top: 2px; width: 64px; height: 64px; object-fit: contain;
  transform-origin: 85% 85%; animation: malletTap 1.15s ease-in-out infinite;
}
.mokugyo-ripple {
  position: absolute; left: 26px; top: 14px; width: 46px; height: 46px; border-radius: 50%;
  border: 2px solid var(--gold); opacity: 0; animation: rippleOut 1.15s ease-out infinite;
}
@keyframes malletTap {
  0%, 100% { transform: rotate(22deg); }
  45% { transform: rotate(-16deg); }
  58% { transform: rotate(10deg); }
}
@keyframes mokugyoPulse {
  0%, 42%, 100% { transform: scale(1); }
  48% { transform: scale(0.96, 1.03); }
}
@keyframes rippleOut {
  0%, 44% { transform: scale(0.4); opacity: 0; border-color: var(--gold); }
  50% { transform: scale(0.7); opacity: 0.85; border-color: var(--gold); }
  100% { transform: scale(1.75); opacity: 0; border-color: var(--cyan); }
}

/* Modal */
.modal-bg {
  display: none; position: fixed; inset: 0; z-index: 100; background: rgba(4,9,18,0.78);
  backdrop-filter: blur(5px); align-items: center; justify-content: center; padding: 16px;
}
.modal-bg.show { display: flex; }
.modal {
  background: var(--panel); border: 1px solid var(--gold); border-radius: 14px;
  padding: 18px 20px; width: 100%; max-width: 460px; box-shadow: 0 20px 60px rgba(0,0,0,0.6);
}
.modal h3 { margin: 0 0 10px 0; color: var(--gold-bright); }
.toast {
  position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%); z-index: 150;
  background: var(--panel-2); border: 1px solid var(--cyan); color: var(--text);
  padding: 9px 16px; border-radius: 10px; box-shadow: 0 10px 28px rgba(0,0,0,0.5); display: none;
}
.toast.show { display: block; }
</style>
</head>
<body>

<button class="exit-immersive-btn" id="btnExitImmersive" onclick="toggleImmersive(false)">Exit Fullscreen (Esc)</button>

<header class="topbar">
  <div class="brand">
    <img src="/assets/logo.png" alt="Roshi Face ID Logo">
    <div>
      <div class="brand-title">Roshi's Face ID Studio</div>
      <div class="brand-sub">Shared Multi-Person Facial Recognition &amp; Deduplicated Faceprint Vault · roshi.face-id.local</div>
    </div>
  </div>
  <div class="top-controls">
    <span class="pill ok" id="pillEngine"><span class="dot live"></span> <span id="lblEngine">Loading…</span></span>
    <span class="pill gold" id="pillHosting" onclick="openTab('hosting')" style="cursor:pointer">LOCAL ONLY</span>
    <button class="icon-btn" id="btnToggleLeft" title="Toggle People Rail" onclick="toggleRail('left')">◧ People</button>
    <button class="icon-btn" id="btnToggleRight" title="Toggle Inspector Rail" onclick="toggleRail('right')">◨ Inspector</button>
    <button class="icon-btn" id="btnTheater" title="Theater Mode (T)" onclick="toggleTheater()">▭ Theater</button>
    <button class="icon-btn" id="btnImmersive" title="Immersive Fullscreen (F)" onclick="toggleImmersive()">⛶ Fullscreen</button>
    <button class="icon-btn cyan" id="btnInstallApp" style="display:none" onclick="openInstallModal()">Install App</button>
  </div>
</header>

<main class="studio-shell">
  <!-- LEFT RAIL: Enrolled People Roster -->
  <aside class="rail rail-left" id="railLeft">
    <div class="pane-hdr">
      <h3>Enrolled People (<span id="lblCount">0</span>)</h3>
      <div class="row">
        <button class="icon-btn" title="Sync people from Voice ID shared registry" onclick="syncShared()">↻ Sync</button>
        <button class="primary icon-btn" onclick="openEnrollModal()">+ Enroll</button>
      </div>
    </div>
    <div style="padding:8px 12px 4px">
      <input id="searchPeople" placeholder="Search people, roles, aliases…" style="width:100%" oninput="renderPeople()">
    </div>
    <div class="pane-body" id="peopleList"></div>
  </aside>
  <div class="splitter" id="splitLeft" title="Drag to resize · Double-click to reset"></div>

  <!-- CENTER STAGE: Live Multi-Face Recognition & Identification Bench -->
  <section class="stage">
    <div class="stage-toolbar">
      <div class="row">
        <button class="primary" id="btnCamStart" onclick="startCamera()">▶ Start Live Camera</button>
        <button id="btnCamStop" onclick="stopCamera()" style="display:none">■ Stop Camera</button>
        <button class="cyan" onclick="burstEnrollCurrent()">📸 Burst Enroll (5 Angles)</button>
        <button onclick="identifyWebcamOnce()">🔍 Identify Now</button>
      </div>
      <div class="row" id="previewModes">
        <button class="icon-btn active" data-mode="overlay" onclick="setPreviewMode('overlay')">Overlay</button>
        <button class="icon-btn" data-mode="landmarks_only" onclick="setPreviewMode('landmarks_only')">Landmarks</button>
        <button class="icon-btn" data-mode="privacy_blur" onclick="setPreviewMode('privacy_blur')">Privacy Blur</button>
        <button class="icon-btn" data-mode="raw" onclick="setPreviewMode('raw')">Raw</button>
      </div>
    </div>

    <div class="stage-viewport">
      <div class="cam-box" id="camBox">
        <img class="feed" id="camFeed" style="display:none" alt="Live Multi-Face Recognition Stream">
        <div class="cam-empty" id="camEmpty">
          <img src="/assets/logo.png" alt="Face ID">
          <div style="font-size:16px;font-weight:700;color:var(--gold-bright);margin-bottom:6px">100% Local Shared Facial Recognition</div>
          <div style="color:var(--muted);line-height:1.45;margin-bottom:14px">
            Enroll each person once and let <strong>Live Chat</strong>, <strong>Visual Sentiment</strong>,
            <strong>Google Meet</strong>, <strong>Voice ID</strong>, and any local AI recognize multiple people
            simultaneously — ~0 MB VRAM, zero duplicated training sets.
          </div>
          <div class="row" style="justify-content:center">
            <button class="primary" onclick="startCamera()">▶ Start Live Camera</button>
            <button class="cyan" onclick="openEnrollModal()">+ Enroll from Photo / Webcam</button>
          </div>
        </div>
      </div>

      <div class="telemetry-bar">
        <div class="metric"><div class="metric-lbl">Recognized Now</div><div class="metric-val" id="mRecognized">None</div></div>
        <div class="metric"><div class="metric-lbl">Faces in View</div><div class="metric-val" id="mFaceCount">0</div></div>
        <div class="metric"><div class="metric-lbl">Distance / Vol</div><div class="metric-val" id="mDistance">away · 70%</div></div>
        <div class="metric"><div class="metric-lbl">Gaze on Screen</div><div class="metric-val" id="mGaze">—</div></div>
      </div>

      <div class="dropzone" id="dropZone">
        <div>
          <strong style="color:var(--cyan)">Identify or Enroll Any Photo</strong>
          <div style="font-size:12px;color:var(--muted)">Drop a group photo or portrait here to test multi-face recognition instantly.</div>
        </div>
        <div class="row">
          <input type="file" id="photoInput" accept="image/*" style="display:none" onchange="handlePhotoFile(this.files[0])">
          <button class="cyan" onclick="document.getElementById('photoInput').click()">📁 Choose Photo to Identify</button>
        </div>
      </div>

      <div class="card" id="identifyResultCard" style="display:none">
        <h4>Latest Multi-Face Identification Result</h4>
        <div id="identifyResultBody"></div>
      </div>
    </div>
  </section>

  <div class="splitter" id="splitRight" title="Drag to resize · Double-click to reset"></div>

  <!-- RIGHT INSPECTOR: Person Dossier / Connected Apps / Hosting & Settings -->
  <aside class="rail rail-right" id="railRight">
    <div class="tabs">
      <button class="tab active" data-tab="person" onclick="openTab('person')">Person</button>
      <button class="tab" data-tab="apps" onclick="openTab('apps')">Apps</button>
      <button class="tab" data-tab="hosting" onclick="openTab('hosting')">Hosting</button>
      <button class="tab" data-tab="settings" onclick="openTab('settings')">Engine</button>
    </div>
    <div class="pane-body" id="inspectorBody"></div>
  </aside>
</main>

<!-- Zen Mokugyo & Mallet Loader -->
<div class="mokugyo-overlay" id="mokugyoLoader">
  <div class="mokugyo-card">
    <div class="mokugyo-stage">
      <div class="mokugyo-ripple"></div>
      <img class="mokugyo-drum" src="/assets/mokugyo.png" alt="Zen Mokugyo">
      <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="Mokugyo Mallet">
    </div>
    <div style="font-weight:700;color:var(--gold-bright);font-size:14.5px" id="mokugyoMsg">Analyzing faceprints…</div>
    <div style="font-size:11.5px;color:var(--muted);margin-top:4px">100% Local ONNX · Zero Cloud Uploads</div>
  </div>
</div>

<!-- Enroll Modal -->
<div class="modal-bg" id="enrollModal">
  <div class="modal">
    <h3>Enroll Person into Shared Face ID Vault</h3>
    <div class="field"><label>Display Name *</label><input id="eName" placeholder="e.g., Alex Rivera"></div>
    <div class="field"><label>Role / Relationship</label><input id="eRole" placeholder="e.g., Host, Co-founder, Family"></div>
    <div class="field"><label>Aliases (comma-separated)</label><input id="eAliases" placeholder="e.g., Alex, Al"></div>
    <div class="field">
      <label>Source Mode</label>
      <select id="eSource" onchange="toggleEnrollSource()">
        <option value="webcam">Live Webcam Burst (5 multi-angle frames)</option>
        <option value="photo">Upload Portrait Photo</option>
      </select>
    </div>
    <div class="field" id="ePhotoWrap" style="display:none">
      <label>Portrait Photo</label>
      <input type="file" id="eFile" accept="image/*">
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:12px">
      <button onclick="closeEnrollModal()">Cancel</button>
      <button class="primary" onclick="submitEnroll()">Enroll Now</button>
    </div>
  </div>
</div>

<!-- Local Desktop App Install Modal (Canonical HTTPS Origin Guarded) -->
<div class="modal-bg" id="installModal">
  <div class="modal">
    <div class="row" style="margin-bottom:8px">
      <img src="/assets/logo.png" style="width:42px;height:42px" alt="Logo">
      <div>
        <h3 style="margin:0">Install Roshi's Face ID as a Local Desktop App</h3>
        <div style="font-size:12px;color:var(--muted)">Launch standalone from Start Menu / Desktop via https://roshi.face-id.local/</div>
      </div>
    </div>
    <p style="color:var(--muted);line-height:1.45;font-size:12.5px">
      Run Face ID Studio in its own chromeless window with auto-waking daemon support and instant one-click access.
    </p>
    <div class="row" style="justify-content:flex-end;margin-top:12px">
      <button onclick="dismissInstall()">Not now</button>
      <button class="primary" onclick="installDesktopApp()">Install App</button>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const CANONICAL_HOST = 'roshi.face-id.local';
let state = {
  people: [],
  selectedId: null,
  selectedDetail: null,
  apps: [],
  status: null,
  hosting: null,
  tab: 'person',
  camRunning: false,
  previewMode: 'overlay',
  deferredPrompt: null,
};

function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(t._tm);
  t._tm = setTimeout(() => t.classList.remove('show'), 3200);
}
function showLoader(msg) {
  document.getElementById('mokugyoMsg').textContent = msg || 'Working…';
  document.getElementById('mokugyoLoader').classList.add('show');
}
function hideLoader() {
  document.getElementById('mokugyoLoader').classList.remove('show');
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  return res.json();
}

/* Resizable & Minimizable Side Panels + Theater + Fullscreen */
function initLayout() {
  const lw = localStorage.getItem('faceid_left_w');
  const rw = localStorage.getItem('faceid_right_w');
  if (lw) document.documentElement.style.setProperty('--left-w', lw + 'px');
  if (rw) document.documentElement.style.setProperty('--right-w', rw + 'px');
  if (localStorage.getItem('faceid_left_collapsed') === '1') toggleRail('left', true, true);
  if (localStorage.getItem('faceid_right_collapsed') === '1') toggleRail('right', true, true);

  setupSplitter('splitLeft', 'railLeft', '--left-w', 'faceid_left_w', 300, false);
  setupSplitter('splitRight', 'railRight', '--right-w', 'faceid_right_w', 340, true);

  document.addEventListener('keydown', (e) => {
    const tag = (e.target && e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 't' || e.key === 'T') { e.preventDefault(); toggleTheater(); }
    if (e.key === 'f' || e.key === 'F') { e.preventDefault(); toggleImmersive(); }
  });
  document.addEventListener('fullscreenchange', () => {
    if (!document.fullscreenElement) {
      document.body.classList.remove('immersive-mode');
      document.body.classList.remove('theater-mode');
    }
  });
}

function setupSplitter(splitId, railId, cssVar, lsKey, defaultW, fromRight) {
  const sp = document.getElementById(splitId);
  const rail = document.getElementById(railId);
  let dragging = false;
  sp.addEventListener('mousedown', (e) => {
    dragging = true; sp.classList.add('dragging'); e.preventDefault();
  });
  sp.addEventListener('dblclick', () => {
    document.documentElement.style.setProperty(cssVar, defaultW + 'px');
    localStorage.setItem(lsKey, String(defaultW));
  });
  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    const w = fromRight ? (window.innerWidth - e.clientX) : e.clientX;
    const clamped = Math.max(210, Math.min(500, w));
    document.documentElement.style.setProperty(cssVar, clamped + 'px');
    localStorage.setItem(lsKey, String(clamped));
  });
  window.addEventListener('mouseup', () => {
    if (dragging) { dragging = false; sp.classList.remove('dragging'); }
  });
}

function toggleRail(side, forceCollapse = null, silent = false) {
  const rail = document.getElementById(side === 'left' ? 'railLeft' : 'railRight');
  const sp = document.getElementById(side === 'left' ? 'splitLeft' : 'splitRight');
  const collapsed = forceCollapse !== null ? forceCollapse : !rail.classList.contains('collapsed');
  rail.classList.toggle('collapsed', collapsed);
  sp.classList.toggle('hidden', collapsed);
  if (!silent) localStorage.setItem(side === 'left' ? 'faceid_left_collapsed' : 'faceid_right_collapsed', collapsed ? '1' : '0');
}

function toggleTheater(force = null) {
  const on = force !== null ? force : !document.body.classList.contains('theater-mode');
  document.body.classList.toggle('theater-mode', on);
  document.getElementById('btnTheater').classList.toggle('active', on);
}

async function toggleImmersive(force = null) {
  const on = force !== null ? force : !document.fullscreenElement;
  try {
    if (on) {
      await document.documentElement.requestFullscreen();
      document.body.classList.add('immersive-mode', 'theater-mode');
    } else if (document.fullscreenElement) {
      await document.exitFullscreen();
      document.body.classList.remove('immersive-mode', 'theater-mode');
    } else {
      document.body.classList.remove('immersive-mode', 'theater-mode');
    }
  } catch (e) {
    document.body.classList.toggle('immersive-mode', on);
    document.body.classList.toggle('theater-mode', on);
  }
}

/* Data Loading */
async function refreshAll() {
  const [st, ppl, apps, host] = await Promise.all([
    api('/api/v1/status'),
    api('/api/v1/persons'),
    api('/api/v1/apps'),
    api('/api/v1/hosting'),
  ]);
  state.status = st;
  state.people = ppl.persons || [];
  state.apps = apps.apps || [];
  state.hosting = host;

  const eng = (st.engine && st.engine.active_engine) || 'ready';
  document.getElementById('lblEngine').textContent = eng === 'sface_onnx_v1' ? 'YuNet + SFace ONNX (~0 MB VRAM)' : eng;
  const hPill = document.getElementById('pillHosting');
  hPill.textContent = host.mode === 'intranet' ? 'INTRANET (LAN)' : 'LOCAL ONLY';
  hPill.className = host.mode === 'intranet' ? 'pill cyan' : 'pill gold';

  state.camRunning = !!(st.camera && st.camera.running);
  updateCameraUI();
  renderPeople();
  if (state.selectedId) {
    await selectPerson(state.selectedId, true);
  } else if (state.people.length && state.tab === 'person') {
    await selectPerson(state.people[0].person_id, true);
  } else {
    renderInspector();
  }
}

function updateCameraUI() {
  const feed = document.getElementById('camFeed');
  const empty = document.getElementById('camEmpty');
  document.getElementById('btnCamStart').style.display = state.camRunning ? 'none' : 'inline-flex';
  document.getElementById('btnCamStop').style.display = state.camRunning ? 'inline-flex' : 'none';
  if (state.camRunning) {
    if (!feed.src || !feed.src.includes('/api/v1/video.mjpg')) {
      feed.src = '/api/v1/video.mjpg?ts=' + Date.now();
    }
    feed.style.display = 'block';
    empty.style.display = 'none';
  } else {
    feed.src = '';
    feed.style.display = 'none';
    empty.style.display = 'block';
  }
}

function renderPeople() {
  const q = (document.getElementById('searchPeople').value || '').trim().toLowerCase();
  const list = state.people.filter(p => !q || (p.display_name + ' ' + p.role + ' ' + (p.aliases||[]).join(' ')).toLowerCase().includes(q));
  document.getElementById('lblCount').textContent = String(list.length);
  const el = document.getElementById('peopleList');
  if (!list.length) {
    el.innerHTML = '<div style="color:var(--muted);text-align:center;padding:24px 10px">No people enrolled yet.<br>Click <strong>+ Enroll</strong> to add someone once for all apps.</div>';
    return;
  }
  el.innerHTML = list.map(p => {
    const sel = p.person_id === state.selectedId ? 'selected' : '';
    const initials = (p.display_name || '?').split(' ').map(s=>s[0]).join('').slice(0,2).toUpperCase();
    const avatar = p.avatar_url
      ? `<img class="avatar" src="${p.avatar_url}" alt="">`
      : `<div class="avatar">${initials}</div>`;
    const voiceBadge = (p.voice_id_ref && p.voice_id_ref.enrolled) ? `<span class="badge green">Voice ID ✓</span>` : '';
    const appCount = (p.source_apps || []).length;
    return `<div class="person-card ${sel}" onclick="selectPerson('${p.person_id}')">
      ${avatar}
      <div class="p-meta">
        <div class="p-name">${esc(p.display_name)}</div>
        <div class="p-sub">
          ${p.role ? `<span>${esc(p.role)}</span>` : ''}
          <span class="badge gold">${p.sample_count} face${p.sample_count===1?'':'s'}</span>
          ${appCount ? `<span class="badge">${appCount} app${appCount===1?'':'s'}</span>` : ''}
          ${voiceBadge}
        </div>
      </div>
    </div>`;
  }).join('');
}

async function selectPerson(pid, quiet = false) {
  state.selectedId = pid;
  const res = await api('/api/v1/persons/' + encodeURIComponent(pid));
  state.selectedDetail = res.person || null;
  if (!quiet) state.tab = 'person';
  renderPeople();
  renderInspector();
}

function openTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  renderInspector();
}

function renderInspector() {
  const box = document.getElementById('inspectorBody');
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === state.tab));

  if (state.tab === 'person') {
    const p = state.selectedDetail;
    if (!p) {
      box.innerHTML = '<div style="color:var(--muted);padding:16px">Select an enrolled person on the left, or click <strong>+ Enroll</strong> to create a shared Face ID profile.</div>';
      return;
    }
    const samples = (p.samples || []).map(s => `
      <div class="sample-tile">
        ${s.has_crop ? `<img src="${s.crop_url}" alt="">` : '<div style="aspect-ratio:1;display:flex;align-items:center;justify-content:center;color:var(--muted)">Vector</div>'}
        <button class="sample-del" title="Remove sample" onclick="deleteSample('${s.sample_id}')">×</button>
        <div class="s-foot"><span>Q ${Math.round((s.quality_score||0)*100)}%</span><span>${esc(s.source_app||'studio')}</span></div>
      </div>
    `).join('');
    box.innerHTML = `
      <div class="card">
        <div class="row" style="justify-content:space-between">
          <div>
            <div style="font-size:16px;font-weight:700;color:var(--gold-bright)">${esc(p.display_name)}</div>
            <div style="font-size:11.5px;color:var(--muted)">${esc(p.person_id)} · ${esc(p.slug)}</div>
          </div>
          <span class="badge green">${esc(p.consent_status)}</span>
        </div>
        <div class="row" style="margin-top:8px">
          <span class="badge gold">${p.sample_count} Deduplicated Samples</span>
          ${(p.voice_id_ref && p.voice_id_ref.enrolled) ? '<span class="badge green">Linked to Voice ID ✓</span>' : '<span class="badge">Face ID Only</span>'}
        </div>
        <div class="row" style="margin-top:10px">
          <button class="cyan icon-btn" onclick="burstEnrollCurrent('${p.person_id}', '${esc(p.display_name)}')">📸 Add Webcam Burst</button>
          <button class="danger icon-btn" onclick="deletePerson('${p.person_id}')">🗑 Delete</button>
        </div>
      </div>
      <div class="card">
        <h4>Faceprint Samples (Deduplicated across Apps)</h4>
        ${samples ? `<div class="sample-grid">${samples}</div>` : '<div style="color:var(--muted);font-size:12px">No face samples enrolled yet — click Add Webcam Burst or Enroll from Photo.</div>'}
      </div>
      <div class="card">
        <h4>Profile &amp; Metadata</h4>
        <div class="field"><label>Display Name</label><input id="edName" value="${esc(p.display_name)}"></div>
        <div class="field"><label>Role / Relationship</label><input id="edRole" value="${esc(p.role||'')}"></div>
        <div class="field"><label>Aliases (comma-separated)</label><input id="edAliases" value="${esc((p.aliases||[]).join(', '))}"></div>
        <div class="field"><label>Notes</label><textarea id="edNotes" rows="2">${esc(p.notes||'')}</textarea></div>
        <button class="primary" onclick="savePersonEdits('${p.person_id}')">Save Profile</button>
      </div>
    `;
    return;
  }

  if (state.tab === 'apps') {
    const rows = state.apps.map(a => `
      <div class="card">
        <div style="font-weight:700;color:var(--cyan)">${esc(a.display_name || a.app_id)}</div>
        <div style="font-size:11.5px;color:var(--muted);margin-top:3px">
          Enrolls: <strong>${a.enroll_count}</strong> · Identifies: <strong>${a.identify_count}</strong> · Presence: <strong>${a.presence_count}</strong>
        </div>
      </div>
    `).join('');
    box.innerHTML = `
      <div class="card">
        <h4>Shared Multi-App Architecture</h4>
        <div style="font-size:12px;color:var(--muted);line-height:1.45">
          Every connected app queries <code>https://roshi.face-id.local/api/v1/identify</code> or <code>/api/v1/presence</code>
          against this single deduplicated vault — zero duplicated training sets across Live Chat, Visual Sentiment, Google Meet, or Hermes.
        </div>
      </div>
      ${rows || '<div style="color:var(--muted);padding:10px">No external app calls recorded yet.</div>'}
    `;
    return;
  }

  if (state.tab === 'hosting') {
    const h = state.hosting || {};
    const isLan = h.mode === 'intranet';
    box.innerHTML = `
      <div class="card">
        <h4>Local-Only &amp; Intranet (LAN) Access</h4>
        <div style="margin-bottom:8px">Mode: <strong style="color:${isLan?'var(--cyan)':'var(--gold-bright)'}">${isLan?'INTRANET (LAN)':'LOCAL ONLY'}</strong></div>
        <div style="font-size:12px;color:var(--muted);margin-bottom:10px">Canonical URL: <a href="https://roshi.face-id.local/" style="color:var(--cyan)">https://roshi.face-id.local/</a></div>
        <div class="row">
          ${isLan
            ? `<button onclick="setHosting('disable_intranet')">Switch to Local Only</button><button class="cyan" onclick="loadLanQr()">Show Phone QR</button><button onclick="setHosting('rotate_token')">Rotate Token</button>`
            : `<button class="cyan" onclick="setHosting('enable_intranet')">Enable Intranet (LAN)</button>`
          }
        </div>
        <div id="qrBox" style="margin-top:12px"></div>
      </div>
    `;
    return;
  }

  if (state.tab === 'settings') {
    const s = (state.status && state.status.settings) || {};
    const mods = (state.status && state.status.engine && state.status.engine.models && state.status.engine.models.models) || {};
    box.innerHTML = `
      <div class="card">
        <h4>Local ONNX Models (~0 MB VRAM)</h4>
        ${Object.values(mods).map(m => `
          <div style="margin-bottom:8px;font-size:12px">
            <strong>${esc(m.filename)}</strong>
            <span class="badge ${m.downloaded?'green':'gold'}">${m.downloaded ? 'Ready' : 'Not Downloaded'}</span>
            <div style="color:var(--muted);font-size:11px">${esc(m.description)}</div>
          </div>
        `).join('')}
        <button class="cyan" onclick="downloadModels()">⬇ Download / Verify ONNX Models</button>
      </div>
      <div class="card">
        <h4>Matching Thresholds</h4>
        <div class="field"><label>Match Threshold (SFace cosine: 0.36–0.50)</label><input id="setThr" type="number" step="0.01" value="${s.match_threshold ?? 0.40}"></div>
        <div class="field"><label>Near-Duplicate Dedup Threshold</label><input id="setDup" type="number" step="0.005" value="${s.near_duplicate_threshold ?? 0.985}"></div>
        <button class="primary" onclick="saveEngineSettings()">Save Settings</button>
      </div>
    `;
  }
}

/* Actions */
async function startCamera() {
  showLoader('Starting live multi-face camera…');
  try {
    const r = await api('/api/v1/camera/start', { method: 'POST', body: JSON.stringify({ preview_mode: state.previewMode }) });
    state.camRunning = !!r.running;
    updateCameraUI();
    showToast(r.last_error || 'Live multi-face recognition active.');
  } finally { hideLoader(); }
}

async function stopCamera() {
  await api('/api/v1/camera/stop', { method: 'POST', body: '{}' });
  state.camRunning = false;
  updateCameraUI();
  showToast('Live camera stopped.');
}

async function setPreviewMode(mode) {
  state.previewMode = mode;
  document.querySelectorAll('#previewModes button').forEach(b => b.classList.toggle('active', b.dataset.mode === mode));
  await api('/api/v1/camera/config', { method: 'POST', body: JSON.stringify({ preview_mode: mode }) });
}

async function identifyWebcamOnce() {
  showLoader('Capturing frame & matching all faces…');
  try {
    const r = await api('/api/v1/identify', { method: 'POST', body: JSON.stringify({ webcam: true, app_id: 'studio_webcam' }) });
    showIdentifyResult(r);
  } finally { hideLoader(); }
}

async function handlePhotoFile(file) {
  if (!file) return;
  showLoader('Detecting & identifying all faces in photo…');
  try {
    const b64 = await fileToBase64(file);
    const r = await api('/api/v1/identify', { method: 'POST', body: JSON.stringify({ image_b64: b64, app_id: 'studio_drop' }) });
    showIdentifyResult(r);
  } finally { hideLoader(); }
}

function showIdentifyResult(r) {
  const card = document.getElementById('identifyResultCard');
  const body = document.getElementById('identifyResultBody');
  card.style.display = 'block';
  if (!r.faces || !r.faces.length) {
    body.innerHTML = '<div style="color:var(--muted)">No faces detected in that image.</div>';
    return;
  }
  body.innerHTML = r.faces.map((f, i) => `
    <div class="row" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.06)">
      <div>
        <strong>Face #${i+1}: ${f.decision === 'matched' ? esc(f.display_name) : f.decision.toUpperCase()}</strong>
        <span style="color:var(--muted);font-size:12px"> · conf ${Math.round((f.confidence||0)*100)}% · sim ${f.similarity}</span>
      </div>
      <span class="badge ${f.decision==='matched'?'green':'gold'}">${esc(f.decision)}</span>
    </div>
  `).join('');
  refreshAll();
}

function openEnrollModal() { document.getElementById('enrollModal').classList.add('show'); }
function closeEnrollModal() { document.getElementById('enrollModal').classList.remove('show'); }
function toggleEnrollSource() {
  document.getElementById('ePhotoWrap').style.display = document.getElementById('eSource').value === 'photo' ? 'flex' : 'none';
}

async function submitEnroll() {
  const name = document.getElementById('eName').value.trim();
  if (!name) return showToast('Enter a display name first.');
  const role = document.getElementById('eRole').value.trim();
  const aliases = document.getElementById('eAliases').value.split(',').map(s=>s.trim()).filter(Boolean);
  const src = document.getElementById('eSource').value;
  closeEnrollModal();
  showLoader(src === 'webcam' ? 'Capturing 5 multi-angle webcam frames…' : 'Extracting & deduplicating faceprint…');
  try {
    let payload = { display_name: name, role, aliases, app_id: 'studio' };
    if (src === 'webcam') {
      payload.webcam = true;
      payload.burst_frames = 5;
    } else {
      const f = document.getElementById('eFile').files[0];
      if (!f) { hideLoader(); return showToast('Select a portrait photo first.'); }
      payload.image_b64 = await fileToBase64(f);
    }
    const r = await api('/api/v1/enroll', { method: 'POST', body: JSON.stringify(payload) });
    if (r.ok && r.person) {
      state.selectedId = r.person.person_id;
      showToast(`Enrolled ${r.person.display_name}!`);
      await refreshAll();
    } else {
      showToast(r.error || 'Enrollment failed.');
    }
  } finally { hideLoader(); }
}

async function burstEnrollCurrent(pid = '', name = '') {
  const targetName = name || (state.selectedDetail && state.selectedDetail.display_name) || '';
  const targetId = pid || (state.selectedDetail && state.selectedDetail.person_id) || '';
  if (!targetName && !targetId) return openEnrollModal();
  showLoader(`Capturing 5 webcam angles for ${targetName}…`);
  try {
    const r = await api('/api/v1/enroll', {
      method: 'POST',
      body: JSON.stringify({ person_id: targetId, display_name: targetName, webcam: true, burst_frames: 5, app_id: 'studio_webcam' }),
    });
    showToast(`Added ${r.samples_enrolled || 0} new sample(s), ${r.samples_deduplicated || 0} deduplicated.`);
    await refreshAll();
  } finally { hideLoader(); }
}

async function savePersonEdits(pid) {
  await api('/api/v1/persons/' + encodeURIComponent(pid), {
    method: 'PATCH',
    body: JSON.stringify({
      display_name: document.getElementById('edName').value.trim(),
      role: document.getElementById('edRole').value.trim(),
      aliases: document.getElementById('edAliases').value.split(',').map(s=>s.trim()).filter(Boolean),
      notes: document.getElementById('edNotes').value.trim(),
    }),
  });
  showToast('Saved profile & synced to shared person_registry.json.');
  await refreshAll();
}

async function deleteSample(sid) {
  await api('/api/v1/samples/' + encodeURIComponent(sid), { method: 'DELETE' });
  showToast('Removed face sample.');
  await refreshAll();
}

async function deletePerson(pid) {
  if (!confirm('Delete this person and all their faceprint samples?')) return;
  await api('/api/v1/persons/' + encodeURIComponent(pid), { method: 'DELETE' });
  state.selectedId = null;
  state.selectedDetail = null;
  showToast('Deleted person.');
  await refreshAll();
}

async function syncShared() {
  const r = await api('/api/v1/persons/sync-shared', { method: 'POST', body: '{}' });
  showToast(`Synced shared registry (${r.imported_from_shared || 0} imported).`);
  await refreshAll();
}

async function downloadModels() {
  showLoader('Downloading YuNet + SFace ONNX models…');
  try {
    await api('/api/v1/models', { method: 'POST', body: JSON.stringify({ action: 'download' }) });
    showToast('Local ONNX models ready!');
    await refreshAll();
  } finally { hideLoader(); }
}

async function saveEngineSettings() {
  await api('/api/v1/settings', {
    method: 'POST',
    body: JSON.stringify({
      match_threshold: parseFloat(document.getElementById('setThr').value),
      near_duplicate_threshold: parseFloat(document.getElementById('setDup').value),
    }),
  });
  showToast('Engine settings saved.');
  await refreshAll();
}

async function setHosting(action) {
  await api('/api/v1/hosting', { method: 'POST', body: JSON.stringify({ action }) });
  await refreshAll();
  if (action === 'enable_intranet') loadLanQr();
}

async function loadLanQr() {
  const r = await api('/api/v1/hosting/share');
  const box = document.getElementById('qrBox');
  if (!box) return;
  if (r.qr_svg) {
    box.innerHTML = `<div style="background:#fff;padding:10px;border-radius:10px;display:inline-block">${r.qr_svg}</div>
      <div style="font-size:11.5px;color:var(--muted);margin-top:6px">Scan on phone/tablet to open on LAN: <br><code>${esc(r.mdns_url || r.ip_url || '')}</code></div>`;
  } else {
    box.innerHTML = `<div style="color:var(--muted)">${esc(r.error || 'Enable Intranet mode first.')}</div>`;
  }
}

/* Live Presence & SSE */
function updateTelemetry(p) {
  if (!p) return;
  const names = (p.recognized_people || []).map(x => `${x.display_name} (${Math.round((x.confidence||0)*100)}%)`);
  document.getElementById('mRecognized').textContent = names.length ? names.join(', ') : (p.face_count ? 'Unknown Face' : 'None');
  document.getElementById('mFaceCount').textContent = String(p.face_count || 0);
  document.getElementById('mDistance').textContent = `${p.distance_estimate || 'away'} · ${p.suggested_volume_pct || 70}%`;
  document.getElementById('mGaze').textContent = p.face_count ? (p.gaze_on_screen ? 'Looking ✓' : 'Turned away') : '—';
}

function initSSE() {
  const es = new EventSource('/api/v1/events');
  es.addEventListener('presence', (ev) => {
    try { updateTelemetry(JSON.parse(ev.data)); } catch {}
  });
  es.addEventListener('enrolled', () => refreshAll());
  setInterval(async () => {
    if (!state.camRunning) return;
    try { updateTelemetry(await api('/api/v1/presence')); } catch {}
  }, 1500);
}

/* PWA & Desktop App Install (Canonical HTTPS Origin Guard) */
function isCanonicalOrigin() {
  return window.location.protocol === 'https:' && window.location.hostname.toLowerCase() === CANONICAL_HOST;
}
async function initPwaInstall() {
  if (!isCanonicalOrigin()) return;
  if ('serviceWorker' in navigator) {
    try { await navigator.serviceWorker.register('/sw.js'); } catch {}
  }
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    state.deferredPrompt = e;
  });
  const st = await api('/api/v1/app/status');
  if (!st.installed) {
    document.getElementById('btnInstallApp').style.display = 'inline-flex';
    if (!st.dismissed) openInstallModal();
  }
}
function openInstallModal() { if (isCanonicalOrigin()) document.getElementById('installModal').classList.add('show'); }
async function dismissInstall() {
  document.getElementById('installModal').classList.remove('show');
  await api('/api/v1/app/dismiss-install', { method: 'POST', body: '{}' });
}
async function installDesktopApp() {
  document.getElementById('installModal').classList.remove('show');
  if (state.deferredPrompt) {
    state.deferredPrompt.prompt();
    state.deferredPrompt = null;
  }
  await api('/api/v1/app/install', { method: 'POST', body: '{}' });
  document.getElementById('btnInstallApp').style.display = 'none';
  showToast("Installed Roshi's Face ID Studio!");
}

/* Helpers */
function esc(s) {
  return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result || ''));
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

/* Drag & Drop Photo Identify */
const dz = document.getElementById('dropZone');
dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
dz.addEventListener('drop', (e) => {
  e.preventDefault(); dz.classList.remove('dragover');
  if (e.dataTransfer.files && e.dataTransfer.files[0]) handlePhotoFile(e.dataTransfer.files[0]);
});

initLayout();
initPwaInstall();
initSSE();
refreshAll();
</script>
</body>
</html>
"""


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or "0")
    if length <= 0:
        return {}
    raw = handler.rfile.read(min(length, 32 * 1024 * 1024))
    if not raw:
        return {}
    data = json.loads(raw.decode("utf-8"))
    return data if isinstance(data, dict) else {}


def _make_handler(service: FaceIDService, *, port: int) -> type[BaseHTTPRequestHandler]:
    class FaceIDHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any, status: int = 200) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, data: bytes, content_type: str, status: int = 200, cache: str = "no-store") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def _check_auth(self) -> bool:
            ok, reason = authorize_request(self.client_address[0], self.headers, service.state_dir)
            if not ok:
                self._send_json({"ok": False, "error": reason}, status=HTTPStatus.FORBIDDEN)
                return False
            return True

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/v1/health":
                self._send_json(
                    {
                        "status": "ok",
                        "ok": True,
                        "service_id": SERVICE_ID,
                        "service_name": SERVICE_NAME,
                        "version": __version__,
                        "canonical_url": f"{CANONICAL_URL}/",
                    }
                )
                return

            if path == "/manifest.webmanifest":
                self._send_bytes(json.dumps(build_web_manifest()).encode("utf-8"), "application/manifest+json; charset=utf-8")
                return

            if path == "/sw.js":
                self._send_bytes(SERVICE_WORKER_JS.encode("utf-8"), "application/javascript; charset=utf-8")
                return

            if path.startswith("/assets/"):
                rel = Path(path[len("/assets/") :]).name
                target = (ASSETS_DIR / rel).resolve()
                if target.is_file() and target.parent == ASSETS_DIR.resolve():
                    ctype, _ = mimetypes.guess_type(str(target))
                    self._send_bytes(target.read_bytes(), ctype or "application/octet-stream", cache="public, max-age=300")
                    return
                self._send_json({"error": "Asset not found"}, status=404)
                return

            if not self._check_auth():
                return

            if path in ("/", "/index.html"):
                self._send_bytes(STUDIO_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return

            if path == "/api/v1/status":
                self._send_json(service.doctor())
                return

            if path == "/api/v1/presence":
                probe = (qs.get("probe", ["0"])[0] or "0").lower() in ("1", "true", "yes")
                app_id = (qs.get("app_id", [""])[0] or "").strip()
                self._send_json(service.get_presence(probe_if_stopped=probe, app_id=app_id))
                return

            if path in ("/api/v1/persons", "/api/v1/people"):
                query = (qs.get("q", [""])[0] or qs.get("query", [""])[0] or "").strip()
                inc = (qs.get("include_samples", ["0"])[0] or "0").lower() in ("1", "true", "yes")
                self._send_json({"ok": True, "persons": service.vault.list_persons(query=query, include_samples=inc)})
                return

            if path.startswith("/api/v1/persons/") or path.startswith("/api/v1/people/"):
                ident = urllib.parse.unquote(path.split("/", 4)[4])
                p = service.vault.get_person(ident, include_samples=True)
                if not p:
                    self._send_json({"ok": False, "error": "Person not found"}, status=404)
                    return
                self._send_json({"ok": True, "person": p})
                return

            if path.startswith("/api/v1/samples/") and path.endswith("/crop"):
                parts = path.strip("/").split("/")
                if len(parts) == 5:
                    sid = urllib.parse.unquote(parts[3])
                    cp = service.vault.get_sample_crop_path(sid)
                    if cp and cp.is_file():
                        self._send_bytes(cp.read_bytes(), "image/jpeg", cache="public, max-age=300")
                        return
                self._send_json({"error": "Crop not found"}, status=404)
                return

            if path == "/api/v1/apps":
                self._send_json({"ok": True, "apps": service.vault.list_connected_apps()})
                return

            if path == "/api/v1/events/recent":
                limit = int(qs.get("limit", ["50"])[0] or 50)
                self._send_json({"ok": True, "events": service.vault.list_recent_events(limit=limit)})
                return

            if path == "/api/v1/models":
                self._send_json({"ok": True, **service.engine.get_status()})
                return

            if path == "/api/v1/policy":
                self._send_json({"ok": True, "policy": load_policy(service.state_dir)})
                return

            if path == "/api/v1/settings":
                self._send_json({"ok": True, "settings": load_engine_settings(service.state_dir)})
                return

            if path == "/api/v1/camera/list":
                self._send_json({"ok": True, "cameras": service.list_available_cameras()})
                return

            if path == "/api/v1/hosting":
                self._send_json(get_hosting_status(service.state_dir, port=port))
                return

            if path == "/api/v1/app/status":
                self._send_json(get_app_install_status(service.state_dir))
                return

            if path == "/api/v1/video.mjpg":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while service.monitor.is_running:
                        frame = service.monitor.get_latest_jpeg()
                        if frame:
                            self.wfile.write(
                                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                + str(len(frame)).encode("ascii")
                                + b"\r\n\r\n"
                                + frame
                                + b"\r\n"
                            )
                            self.wfile.flush()
                        time.sleep(0.14)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                return

            if path == "/api/v1/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = service.events.subscribe()
                try:
                    init_pres = service.get_presence()
                    self.wfile.write(f"event: presence\ndata: {json.dumps(init_pres)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15.0)
                            self.wfile.write(
                                f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n".encode("utf-8")
                            )
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                finally:
                    service.events.unsubscribe(q)
                return

            self._send_json({"ok": False, "error": f"Not found: {path}"}, status=404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if not self._check_auth():
                return

            try:
                body = _read_json_body(self)
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON body: {exc}"}, status=400)
                return

            try:
                if path in ("/api/v1/persons", "/api/v1/people"):
                    p = service.vault.upsert_person(
                        display_name=str(body.get("display_name") or ""),
                        person_id=str(body.get("person_id") or ""),
                        slug=str(body.get("slug") or ""),
                        aliases=body.get("aliases"),
                        role=str(body.get("role") or ""),
                        entity_type=str(body.get("entity_type") or "human"),
                        tags=body.get("tags"),
                        notes=str(body.get("notes") or ""),
                        consent_status=str(body.get("consent_status") or "consented"),
                        app_id=str(body.get("app_id") or "api"),
                        app_external_id=str(body.get("app_external_id") or ""),
                        app_links=body.get("app_links"),
                    )
                    self._send_json({"ok": True, "person": p})
                    return

                if path == "/api/v1/persons/sync-shared":
                    self._send_json({"ok": True, **service.vault.sync_from_shared_registry()})
                    return

                if path == "/api/v1/persons/merge":
                    res = service.vault.merge_people(
                        source_identifier=str(body.get("source_person_id") or body.get("source") or ""),
                        target_identifier=str(body.get("target_person_id") or body.get("target") or ""),
                    )
                    self._send_json({"ok": True, **res})
                    return

                if path == "/api/v1/enroll":
                    if body.get("folder_path"):
                        res = service.enroll_from_folder(
                            folder_path=str(body["folder_path"]),
                            display_name=str(body.get("display_name") or ""),
                            person_id=str(body.get("person_id") or ""),
                            role=str(body.get("role") or ""),
                            app_id=str(body.get("app_id") or "api"),
                        )
                    elif body.get("webcam") or body.get("use_webcam"):
                        res = service.enroll_from_webcam(
                            display_name=str(body.get("display_name") or ""),
                            person_id=str(body.get("person_id") or ""),
                            slug=str(body.get("slug") or ""),
                            role=str(body.get("role") or ""),
                            aliases=body.get("aliases"),
                            entity_type=str(body.get("entity_type") or "human"),
                            tags=body.get("tags"),
                            notes=str(body.get("notes") or ""),
                            consent_status=str(body.get("consent_status") or "consented"),
                            app_id=str(body.get("app_id") or "api_webcam"),
                            burst_frames=int(body.get("burst_frames") or 5),
                            camera_index=body.get("camera_index"),
                        )
                    else:
                        res = service.enroll_from_image(
                            display_name=str(body.get("display_name") or ""),
                            person_id=str(body.get("person_id") or ""),
                            slug=str(body.get("slug") or ""),
                            role=str(body.get("role") or ""),
                            aliases=body.get("aliases"),
                            entity_type=str(body.get("entity_type") or "human"),
                            tags=body.get("tags"),
                            notes=str(body.get("notes") or ""),
                            consent_status=str(body.get("consent_status") or "consented"),
                            app_id=str(body.get("app_id") or "api"),
                            app_external_id=str(body.get("app_external_id") or ""),
                            source_label=str(body.get("source_label") or ""),
                            image_path=body.get("image_path"),
                            image_b64=body.get("image_b64"),
                            face_index=int(body.get("face_index") or 0),
                            allow_whole_image_fallback=bool(body.get("allow_whole_image_fallback", False)),
                            force_keep=bool(body.get("force_keep", False)),
                        )
                    self._send_json(res, status=200 if res.get("ok") else 400)
                    return

                if path == "/api/v1/identify":
                    res = service.identify(
                        image_path=body.get("image_path"),
                        image_b64=body.get("image_b64"),
                        use_webcam=bool(body.get("webcam") or body.get("use_webcam")),
                        camera_index=body.get("camera_index"),
                        app_id=str(body.get("app_id") or "api"),
                        session_id=str(body.get("session_id") or ""),
                        candidate_person_ids=body.get("candidate_person_ids"),
                        threshold=body.get("threshold"),
                        max_faces=int(body.get("max_faces") or 16),
                        allow_whole_image_fallback=bool(body.get("allow_whole_image_fallback", False)),
                    )
                    self._send_json(res)
                    return

                if path == "/api/v1/verify":
                    res = service.verify(
                        person_identifier=str(body.get("person_id") or body.get("person") or body.get("display_name") or ""),
                        image_path=body.get("image_path"),
                        image_b64=body.get("image_b64"),
                        use_webcam=bool(body.get("webcam") or body.get("use_webcam")),
                        camera_index=body.get("camera_index"),
                        app_id=str(body.get("app_id") or "api"),
                        threshold=body.get("threshold"),
                        allow_whole_image_fallback=bool(body.get("allow_whole_image_fallback", False)),
                    )
                    self._send_json(res)
                    return

                if path == "/api/v1/identify-video":
                    res = service.identify_video(
                        video_path=str(body.get("video_path") or ""),
                        sample_fps=float(body.get("sample_fps") or 1.0),
                        max_frames=int(body.get("max_frames") or 240),
                        app_id=str(body.get("app_id") or "api_video"),
                        threshold=body.get("threshold"),
                    )
                    self._send_json(res)
                    return

                if path == "/api/v1/camera/start":
                    self._send_json(
                        service.monitor.start(
                            camera_index=body.get("camera_index"),
                            preview_mode=body.get("preview_mode"),
                            fps=body.get("fps"),
                        )
                    )
                    return

                if path == "/api/v1/camera/stop":
                    self._send_json(service.monitor.stop())
                    return

                if path == "/api/v1/camera/config":
                    self._send_json(
                        service.monitor.set_config(
                            camera_index=body.get("camera_index"),
                            preview_mode=body.get("preview_mode"),
                            fps=body.get("fps"),
                        )
                    )
                    return

                if path == "/api/v1/models":
                    self._send_json(service.ensure_models())
                    return

                if path == "/api/v1/settings":
                    self._send_json({"ok": True, "settings": service.update_settings(body)})
                    return

                if path == "/api/v1/policy":
                    updated = save_policy(body, state_dir=service.state_dir)
                    self._send_json({"ok": True, "policy": updated})
                    return

                if path == "/api/v1/hosting":
                    act = str(body.get("action") or "status").lower()
                    if act == "enable_intranet":
                        self._send_json(enable_intranet(service.state_dir, require_auth=bool(body.get("require_auth", True)), port=port))
                    elif act == "disable_intranet":
                        self._send_json(disable_intranet(service.state_dir, port=port))
                    elif act == "rotate_token":
                        self._send_json(rotate_token(service.state_dir, port=port))
                    else:
                        self._send_json(get_hosting_status(service.state_dir, port=port))
                    return

                if path == "/api/v1/app/install":
                    self._send_json(mark_app_install_state(installed=True, dismissed=False, state_dir=service.state_dir))
                    return

                if path == "/api/v1/app/dismiss-install":
                    self._send_json(mark_app_install_state(dismissed=True, state_dir=service.state_dir))
                    return

                if path == "/api/v1/app/open":
                    if not is_loopback_request(self.client_address[0], self.headers):
                        self._send_json({"error": "Loopback only"}, status=403)
                        return
                    self._send_json(open_dashboard_window(port=port))
                    return

                self._send_json({"ok": False, "error": f"Not found: {path}"}, status=404)
            except PolicyLockedError as exc:
                self._send_json({"ok": False, "error": "PolicyLockedError", "message": str(exc)}, status=403)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

        def do_PATCH(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if not self._check_auth():
                return
            if path.startswith("/api/v1/persons/") or path.startswith("/api/v1/people/"):
                ident = urllib.parse.unquote(path.split("/", 4)[4])
                body = _read_json_body(self)
                p = service.vault.upsert_person(
                    person_id=ident,
                    display_name=str(body.get("display_name") or ""),
                    slug=str(body.get("slug") or ""),
                    aliases=body.get("aliases"),
                    role=str(body.get("role") or ""),
                    entity_type=str(body.get("entity_type") or ""),
                    tags=body.get("tags"),
                    notes=str(body.get("notes") or ""),
                    consent_status=str(body.get("consent_status") or ""),
                    app_links=body.get("app_links"),
                )
                self._send_json({"ok": True, "person": p})
                return
            self._send_json({"ok": False, "error": "Not found"}, status=404)

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if not self._check_auth():
                return
            if path.startswith("/api/v1/persons/") or path.startswith("/api/v1/people/"):
                ident = urllib.parse.unquote(path.split("/", 4)[4])
                self._send_json(service.vault.delete_person(ident))
                return
            if path.startswith("/api/v1/samples/"):
                sid = urllib.parse.unquote(path.split("/", 4)[4])
                self._send_json(service.vault.delete_sample(sid))
                return
            self._send_json({"ok": False, "error": "Not found"}, status=404)

    def _get_lan_state(_handler: Any) -> dict[str, Any]:
        cfg = load_hosting_config(service.state_dir)
        return {
            "intranet_enabled": cfg.get("mode") == "intranet",
            "require_auth": bool(cfg.get("require_auth", True)),
            "bearer_token": str(os.environ.get(TOKEN_ENV_VAR) or cfg.get("bearer_token") or "").strip(),
            "port": int(port),
        }

    return wrap_handler_with_lan_share(
        FaceIDHandler,
        service_name=SERVICE_NAME,
        local_hostname=CANONICAL_HOSTNAME,
        get_state_fn=_get_lan_state,
    )


def create_http_server(
    *,
    service: FaceIDService | None = None,
    port: int = DEFAULT_DASHBOARD_PORT,
    host: str | None = None,
) -> tuple[ThreadingHTTPServer, FaceIDService, int]:
    svc = service or FaceIDService()
    cfg = load_hosting_config(svc.state_dir)
    bind_host = host or ("0.0.0.0" if cfg.get("mode") == "intranet" else "127.0.0.1")
    handler_cls = _make_handler(svc, port=port)
    httpd, actual_port, _fell_back = bind_http_server_with_fallback(ThreadingHTTPServer, bind_host, int(port), handler_cls)
    return httpd, svc, actual_port


def serve_dashboard(*, port: int = DEFAULT_DASHBOARD_PORT, host: str | None = None) -> None:
    httpd, svc, actual_port = create_http_server(port=port, host=host)
    cfg = load_hosting_config(svc.state_dir)
    expected_exp = "intranet" if cfg.get("mode") == "intranet" else "local_only"
    register_with_server_manager(port=actual_port, expected_exposure=expected_exp)
    sys.stderr.write(f"[{SERVICE_ID}] Serving Studio at {CANONICAL_URL}/ (bound port {actual_port})\n")
    sys.stderr.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        svc.monitor.stop()
        httpd.server_close()
