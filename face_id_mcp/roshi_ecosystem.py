"""Zero-dependency Roshi / TWiN ecosystem discovery & sibling MCP integration for Roshi's Face ID MCP.

Behavior:
  - Auto-detects `roshi-server-manager-mcp` (https://roshi.servers.local) and registers
    `roshi-face-id-mcp` under canonical URL `https://roshi.face-id.local` on port `8818`
    with `auto_start=False` (on-demand per Core Boot Quartet policy).
  - Detects sibling `roshi-voice-id-mcp` (https://roshi.voice-id.local, port 8817),
    `roshi-live-chat-mcp` (https://roshi.livechat.local, port 8814), and
    `roshi-visual-sentiment-mcp` (https://roshi.visual-sentiment.local, port 8816).
  - Publishes `identity.face.*` events to `roshi-agent-board-mcp` (https://roshi.board.local)
    on channel `identity` using the shared `roshi.identity.v1` envelope.
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import CANONICAL_HOSTNAME, CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_BLURB, SERVICE_ID, SERVICE_NAME

SERVER_MANAGER_URL = os.environ.get("ROSHI_SERVER_MANAGER_URL", "https://roshi.servers.local").rstrip("/")
MODEL_MANAGER_URL = os.environ.get("ROSHI_MODEL_MANAGER_URL", "https://roshi.models.local").rstrip("/")
SPEECH_DAEMON_URL = os.environ.get("ROSHI_SPEECH_DAEMON_URL", "https://roshi.speech.local").rstrip("/")
AGENT_BOARD_URL = os.environ.get("ROSHI_AGENT_BOARD_URL", "https://roshi.board.local").rstrip("/")
ENVIRONMENT_URL = os.environ.get("ROSHI_ENVIRONMENT_URL", "https://roshi.env.local").rstrip("/")
VOICE_ID_URL = os.environ.get("ROSHI_VOICE_ID_URL", "https://roshi.voice-id.local").rstrip("/")
LIVE_CHAT_URL = os.environ.get("ROSHI_LIVE_CHAT_URL", "https://roshi.livechat.local").rstrip("/")
VISUAL_SENTIMENT_URL = os.environ.get("ROSHI_VISUAL_SENTIMENT_URL", "https://roshi.visual-sentiment.local").rstrip("/")

ROSHI_LOCAL_CA_PATH = Path.home() / ".roshi-server-manager-mcp" / "certs" / "roshi-local-ca.crt"

_INTERNAL_FALLBACK_PORTS: dict[str, int] = {
    "roshi.servers.local": 8790,
    "roshi.models.local": 8780,
    "roshi.board.local": 8785,
    "roshi.speech.local": 8765,
    "roshi.env.local": 8795,
    "roshi.livechat.local": 8814,
    "roshi.visual-sentiment.local": 8816,
    "roshi.voice-id.local": 8817,
    "roshi.face-id.local": DEFAULT_DASHBOARD_PORT,
}

_LOCAL_OPENER_CACHE: tuple[float | None, urllib.request.OpenerDirector] | None = None


def _build_local_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if ROSHI_LOCAL_CA_PATH.exists():
        try:
            ctx.load_verify_locations(cafile=str(ROSHI_LOCAL_CA_PATH))
        except Exception:
            pass
    return ctx


def get_local_opener() -> urllib.request.OpenerDirector:
    global _LOCAL_OPENER_CACHE
    try:
        mtime: float | None = ROSHI_LOCAL_CA_PATH.stat().st_mtime if ROSHI_LOCAL_CA_PATH.exists() else None
    except OSError:
        mtime = None
    if _LOCAL_OPENER_CACHE is None or _LOCAL_OPENER_CACHE[0] != mtime:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=_build_local_ssl_context()),
        )
        _LOCAL_OPENER_CACHE = (mtime, opener)
    return _LOCAL_OPENER_CACHE[1]


def _fallback_loopback_url(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in _INTERNAL_FALLBACK_PORTS:
        return None
    port = _INTERNAL_FALLBACK_PORTS[host]
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    return f"http://127.0.0.1:{port}{path}{query}"


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 0.7,
) -> dict[str, Any] | None:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    opener = get_local_opener()
    urls = [url]
    fallback = _fallback_loopback_url(url)
    if fallback:
        urls.append(fallback)
    for target in urls:
        req = urllib.request.Request(target, data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
    return None


def is_server_manager_running() -> bool:
    res = _http_json("GET", f"{SERVER_MANAGER_URL}/api/v1/health", timeout=0.45)
    return bool(isinstance(res, dict) and res.get("status") == "ok")


def is_model_manager_running() -> bool:
    res = _http_json("GET", f"{MODEL_MANAGER_URL}/api/v1/health", timeout=0.45)
    return bool(isinstance(res, dict) and res.get("status") == "ok")


def is_environment_running() -> bool:
    res = _http_json("GET", f"{ENVIRONMENT_URL}/api/v1/health", timeout=0.45)
    return bool(isinstance(res, dict) and res.get("status") == "ok")


def is_agent_board_running() -> bool:
    res = _http_json("GET", f"{AGENT_BOARD_URL}/api/health", timeout=0.45)
    return bool(isinstance(res, dict) and (res.get("status") == "ok" or res.get("ok") is True))


def is_voice_id_running() -> bool:
    res = _http_json("GET", f"{VOICE_ID_URL}/api/v1/health", timeout=0.45)
    return bool(isinstance(res, dict) and (res.get("status") == "ok" or res.get("ok") is True))


def is_live_chat_running() -> bool:
    res = _http_json("GET", f"{LIVE_CHAT_URL}/api/v1/health", timeout=0.45)
    return bool(isinstance(res, dict) and (res.get("status") == "ok" or res.get("ok") is True))


def is_visual_sentiment_running() -> bool:
    res = _http_json("GET", f"{VISUAL_SENTIMENT_URL}/api/v1/health", timeout=0.45)
    return bool(isinstance(res, dict) and (res.get("status") == "ok" or res.get("ok") is True))


def _resolve_managed_launch_spec(port: int = DEFAULT_DASHBOARD_PORT) -> dict[str, Any]:
    pkg_root = Path(__file__).resolve().parent.parent
    installed_plugin = Path.home() / ".gemini" / "config" / "plugins" / SERVICE_ID
    cwd = installed_plugin if installed_plugin.exists() else pkg_root

    venv_dir = Path.home() / ".cache" / SERVICE_ID / "venv"
    branded_exe: Path | None = None
    extra_env: dict[str, str] = {}
    if venv_dir.exists():
        try:
            from .process_identity import ensure_branded_launcher

            logo_png = cwd / "assets" / "logo.png"
            cand, extra = ensure_branded_launcher(
                plugin_id=SERVICE_ID,
                display_name=SERVICE_NAME,
                venv_dir=venv_dir,
                logo_png_path=logo_png if logo_png.exists() else None,
            )
            if cand.exists():
                branded_exe = cand
                extra_env.update(extra)
        except Exception:
            pass

    cmd = str(branded_exe) if branded_exe else sys.executable
    env = {"PYTHONPATH": str(cwd), **extra_env}
    return {
        "command": cmd,
        "args": ["-m", "face_id_mcp.cli", "hosting", "start", "--port", str(int(port))],
        "cwd": str(cwd),
        "env": env,
    }


def register_with_server_manager(
    *,
    port: int = DEFAULT_DASHBOARD_PORT,
    expected_exposure: str = "local_only",
    local_hostname: str = CANONICAL_HOSTNAME,
) -> dict[str, Any]:
    """Register Roshi's Face ID MCP with Server Manager (`managed=True`, `auto_start=False`)."""
    canonical_url = f"https://{local_hostname}"
    if not is_server_manager_running():
        return {"registered": False, "server_manager_online": False, "opted_out_ok": True, "url": canonical_url}

    launch = _resolve_managed_launch_spec(port=port)
    payload: dict[str, Any] = {
        "server_id": SERVICE_ID,
        "name": SERVICE_NAME,
        "blurb": SERVICE_BLURB,
        "local_hostname": local_hostname,
        "port": int(port),
        "bind_host": "127.0.0.1",
        "expected_exposure": expected_exposure,
        "category": "ai-vision",
        "avatar_kind": "preset",
        "avatar_value": "ai-core",
        "health_url": f"{canonical_url}/api/v1/health",
        "command": launch["command"],
        "args": launch["args"],
        "cwd": launch["cwd"],
        "env": launch["env"],
        "tags": [
            "roshi-mcp",
            "twin",
            "face-id",
            "facial-recognition",
            "identity",
            "multi-person",
            "sface",
            "yunet",
            "on-demand-wake",
        ],
        "managed": True,
        "auto_start": False,
        "auto_restart": False,
        "allow_port_conflict": True,
    }
    res = _http_json("POST", f"{SERVER_MANAGER_URL}/api/v1/servers", payload=payload, timeout=1.5)
    return {
        "registered": bool(res and (res.get("status") == "ok" or res.get("ok") is True)),
        "server_manager_online": True,
        "url": canonical_url,
        "local_hostname": local_hostname,
        "response": res,
    }


def is_local_dashboard_healthy(port: int = DEFAULT_DASHBOARD_PORT, timeout: float = 0.6) -> bool:
    res = _http_json("GET", f"http://127.0.0.1:{int(port)}/api/v1/health", timeout=timeout)
    return bool(isinstance(res, dict) and res.get("status") == "ok")


def ensure_service_started_via_server_manager(
    *,
    port: int = DEFAULT_DASHBOARD_PORT,
    expected_exposure: str = "local_only",
    wait_seconds: float = 8.0,
) -> dict[str, Any]:
    import time

    if is_local_dashboard_healthy(port=port):
        register_with_server_manager(port=port, expected_exposure=expected_exposure)
        return {
            "started": False,
            "already_running": True,
            "managed_by": "server_manager" if is_server_manager_running() else "standalone",
            "canonical_url": f"{CANONICAL_URL}/",
        }

    if not is_server_manager_running():
        return {
            "started": False,
            "already_running": False,
            "server_manager_online": False,
            "canonical_url": f"{CANONICAL_URL}/",
        }

    register_with_server_manager(port=port, expected_exposure=expected_exposure)
    start_res = _http_json(
        "POST",
        f"{SERVER_MANAGER_URL}/api/v1/servers/{SERVICE_ID}/start",
        payload={},
        timeout=3.0,
    )
    deadline = time.monotonic() + max(1.0, float(wait_seconds))
    while time.monotonic() < deadline:
        if is_local_dashboard_healthy(port=port, timeout=0.5):
            return {
                "started": True,
                "already_running": False,
                "managed_by": "server_manager",
                "canonical_url": f"{CANONICAL_URL}/",
                "server_manager_response": start_res,
            }
        time.sleep(0.25)

    return {
        "started": False,
        "already_running": False,
        "server_manager_online": True,
        "managed_by": "server_manager",
        "canonical_url": f"{CANONICAL_URL}/",
        "server_manager_response": start_res,
    }


def ensure_canonical_hostname_viable(
    *,
    hostname: str = CANONICAL_HOSTNAME,
    port: int = DEFAULT_DASHBOARD_PORT,
    health_path: str = "/api/v1/health",
    timeout: float = 1.5,
) -> dict[str, Any]:
    url = f"https://{hostname}{health_path}"
    dns_ok = False
    try:
        socket.getaddrinfo(hostname, 443)
        dns_ok = True
    except OSError:
        dns_ok = False

    if not dns_ok:
        register_with_server_manager(port=port, local_hostname=hostname)
        try:
            socket.getaddrinfo(hostname, 443)
            dns_ok = True
        except OSError:
            dns_ok = False

    https_ok = False
    error = ""
    if dns_ok:
        try:
            req = urllib.request.Request(url, method="GET")
            with get_local_opener().open(req, timeout=timeout) as resp:
                https_ok = 200 <= resp.status < 300
        except Exception as exc:
            error = str(exc)

    return {
        "viable": bool(dns_ok and https_ok),
        "hostname": hostname,
        "canonical_url": f"https://{hostname}/",
        "dns_resolved": dns_ok,
        "https_healthy": https_ok,
        "error": error,
    }


def publish_agent_board_event(
    *,
    subject: str,
    body: str,
    topic: str = "identity.face.recognized",
    channel_name: str = "identity",
    priority: str = "normal",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not is_agent_board_running():
        return {"published": False, "agent_board_online": False}
    payload: dict[str, Any] = {
        "scope": "channel",
        "channel_name": channel_name,
        "topic": topic,
        "priority": priority,
        "subject": subject,
        "body": body,
    }
    if metadata:
        payload["metadata"] = metadata
    res = _http_json(
        "POST",
        f"{AGENT_BOARD_URL}/api/messages",
        payload=payload,
        timeout=1.2,
    )
    return {"published": bool(res), "agent_board_online": True}


_ECO_CACHE: tuple[float, dict[str, Any]] | None = None


def get_ecosystem_status(*, max_age_sec: float = 5.0) -> dict[str, Any]:
    global _ECO_CACHE
    import concurrent.futures
    import time

    now = time.monotonic()
    if _ECO_CACHE is not None and (now - _ECO_CACHE[0]) < max_age_sec:
        return dict(_ECO_CACHE[1])

    with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
        f_sm = pool.submit(is_server_manager_running)
        f_env = pool.submit(is_environment_running)
        f_mm = pool.submit(is_model_manager_running)
        f_ab = pool.submit(is_agent_board_running)
        f_vi = pool.submit(is_voice_id_running)
        f_lc = pool.submit(is_live_chat_running)
        f_vs = pool.submit(is_visual_sentiment_running)
        out = {
            "service_id": SERVICE_ID,
            "canonical_url": f"{CANONICAL_URL}/",
            "auto_start": False,
            "server_manager_online": f_sm.result(),
            "environment_online": f_env.result(),
            "model_manager_online": f_mm.result(),
            "agent_board_online": f_ab.result(),
            "voice_id_sibling_online": f_vi.result(),
            "live_chat_sibling_online": f_lc.result(),
            "visual_sentiment_sibling_online": f_vs.result(),
        }
    _ECO_CACHE = (now, out)
    return dict(out)
