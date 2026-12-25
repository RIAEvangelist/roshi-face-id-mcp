"""Accessibility, WAI-ARIA, responsive layout & 10-locale auto-init tests for Roshi's Face ID MCP."""

from __future__ import annotations

import re
import threading
import urllib.request
from pathlib import Path

from face_id_mcp.dashboard import STUDIO_HTML, create_http_server
from face_id_mcp.lan_share import LAN_SHARE_WIDGET_SCRIPT, render_lan_signin_gate_html
from face_id_mcp.service import FaceIDService

REPO_ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = REPO_ROOT / "site"
SUPPORTED_LOCALES = ("en", "es", "zh", "hi", "ar", "pt", "fr", "ja", "de", "ko")


def test_static_site_wai_aria_and_landmarks() -> None:
    pages = ("index.html", "architecture.html", "tools.html", "privacy.html")
    for page in pages:
        html = (SITE_DIR / page).read_text(encoding="utf-8")
        assert 'class="skip-link"' in html
        assert 'href="#main-content"' in html
        assert "<header" in html
        assert "<nav" in html
        assert '<main class="wrap" id="main-content" tabindex="-1">' in html
        assert '<footer role="contentinfo">' in html
        assert 'id="siteLocaleSelect"' in html
        assert 'id="navToggleBtn"' in html
        assert 'id="siteLiveStatus"' in html
        assert 'aria-live="polite"' in html
        assert f'href="{page}" aria-current="page"' in html or f'aria-current="page"' in html
        assert 'src="app.js"' in html
        assert 'alt=""' in html
        if "<table" in html:
            assert 'class="table-wrap"' in html
            assert '<th scope="col">' in html


def test_static_site_styles_and_locale_script() -> None:
    css = (SITE_DIR / "styles.css").read_text(encoding="utf-8")
    assert ":focus-visible" in css
    assert ".skip-link" in css
    assert ".table-wrap" in css
    assert "minmax(min(240px, 100%), 1fr)" in css
    assert "@media (max-width: 720px)" in css

    app_js = (SITE_DIR / "app.js").read_text(encoding="utf-8")
    for loc in SUPPORTED_LOCALES:
        assert f"'{loc}'" in app_js or f"{loc}:" in app_js
    assert "navigator.languages" in app_js
    assert "Intl.Locale" in app_js
    assert "dir = loc === 'ar' ? 'rtl' : 'ltr'" in app_js
    assert "aria-current" in app_js


def test_studio_dashboard_wai_aria_responsive_and_locales() -> None:
    assert '<html lang="en" dir="ltr">' in STUDIO_HTML
    assert 'class="skip-link" href="#main-stage"' in STUDIO_HTML
    assert 'id="studioLiveStatus"' in STUDIO_HTML
    assert '<header class="topbar" role="banner">' in STUDIO_HTML
    assert '<main class="studio-shell">' in STUDIO_HTML
    assert 'id="railLeft" aria-label="Enrolled people roster"' in STUDIO_HTML
    assert 'id="main-stage" tabindex="-1"' in STUDIO_HTML
    assert 'id="railRight" aria-label="Person and system inspector"' in STUDIO_HTML
    assert 'role="tablist"' in STUDIO_HTML
    assert 'role="tab"' in STUDIO_HTML
    assert 'role="tabpanel"' in STUDIO_HTML
    assert 'aria-controls="inspectorBody"' in STUDIO_HTML
    assert 'aria-labelledby="tab-person"' in STUDIO_HTML
    assert 'role="dialog" aria-modal="true" aria-labelledby="enrollModalTitle"' in STUDIO_HTML
    assert 'role="dialog" aria-modal="true" aria-labelledby="installModalTitle"' in STUDIO_HTML
    assert 'for="searchPeople"' in STUDIO_HTML
    assert 'for="eName"' in STUDIO_HTML
    assert 'for="eSource"' in STUDIO_HTML
    assert 'id="studioLocaleSelect"' in STUDIO_HTML
    assert ":focus-visible" in STUDIO_HTML
    assert "@media (prefers-reduced-motion: reduce)" in STUDIO_HTML
    assert "@media (max-width: 900px)" in STUDIO_HTML
    assert "STUDIO_SUPPORTED_LOCALES = ['en', 'es', 'zh', 'hi', 'ar', 'pt', 'fr', 'ja', 'de', 'ko']" in STUDIO_HTML
    assert "navigator.languages" in STUDIO_HTML
    assert "Intl.Locale" in STUDIO_HTML
    assert "trapModalFocus" in STUDIO_HTML
    assert "ArrowRight" in STUDIO_HTML and "ArrowLeft" in STUDIO_HTML
    for tab in ("person", "apps", "hosting", "settings"):
        assert re.search(rf'id="tab-{tab}"', STUDIO_HTML)


def test_lan_share_gate_and_widget_accessibility() -> None:
    gate = render_lan_signin_gate_html("Roshi's Face ID MCP", canonical_hostname="roshi.face-id.local").decode("utf-8")
    assert 'class="skip-link" href="#main-content"' in gate
    assert '<main class="card" id="main-content" tabindex="-1">' in gate
    assert 'for="tok-input"' in gate
    assert 'id="lanLocaleSelect"' in gate
    assert 'aria-live="polite"' in gate
    assert ":focus-visible" in gate
    assert "Intl.Locale" in gate
    assert "navigator.languages" in gate
    for loc in SUPPORTED_LOCALES:
        assert f'"{loc}"' in gate or f"{loc}:" in gate
    assert "calc(100vw - 32px)" in LAN_SHARE_WIDGET_SCRIPT
    assert 'aria-pressed="' in LAN_SHARE_WIDGET_SCRIPT


def test_studio_http_serves_accessible_root(tmp_path: Path) -> None:
    svc = FaceIDService(
        vault_dir=tmp_path / "vault",
        state_dir=tmp_path / "state",
        models_dir=tmp_path / "models",
        shared_dir=tmp_path / "shared",
        auto_download_models=False,
        preferred_engine="geometric_hog_v1",
    )
    httpd, _svc, port = create_http_server(service=svc, port=0, host="127.0.0.1")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            body = resp.read().decode("utf-8")
            assert resp.status == 200
        assert 'id="studioLocaleSelect"' in body
        assert 'href="#main-stage"' in body
        assert 'role="tablist"' in body
    finally:
        httpd.shutdown()
        httpd.server_close()
