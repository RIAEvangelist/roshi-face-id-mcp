"""Shared cross-MCP Person Registry (`roshi.person_registry.v1`) synchronized with sibling `roshi-voice-id-mcp`.

Maintains one canonical, lock-guarded JSON registry at `<TWiN/Roshi-MCP>/shared/person_registry.json`
so `roshi-face-id-mcp` (`https://roshi.face-id.local/`) and `roshi-voice-id-mcp` (`https://roshi.voice-id.local/`)
automatically link faceprints and voiceprints to the exact same `person_id` (`per_<12hex>`) without
creating duplicate people across apps.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import PERSON_REGISTRY_SCHEMA_VERSION
from .config import ensure_private_dir, get_shared_dir

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_slug(text: str) -> str:
    cleaned = _SLUG_RE.sub("-", str(text or "").strip().lower()).strip("-")
    return cleaned or f"person-{uuid.uuid4().hex[:6]}"


def generate_person_id(seed: str = "") -> str:
    if seed:
        digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
        return f"per_{digest}"
    return f"per_{uuid.uuid4().hex[:12]}"


def get_person_registry_path(shared_dir: Path | str | None = None) -> Path:
    base = Path(shared_dir).expanduser().resolve() if shared_dir else get_shared_dir()
    return base / "person_registry.json"


@contextmanager
def _file_lock(lock_path: Path, timeout_sec: float = 3.0) -> Iterator[None]:
    """Cross-platform cooperative lock file guard for atomic multi-MCP JSON updates."""
    ensure_private_dir(lock_path.parent)
    deadline = time.monotonic() + timeout_sec
    fd: int | None = None
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}:{time.time()}\n".encode("ascii"))
            break
        except FileExistsError:
            # Break stale locks older than 15 seconds
            try:
                if lock_path.exists() and (time.time() - lock_path.stat().st_mtime) > 15.0:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                break
            time.sleep(0.03)
        except OSError:
            break
    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass


def _empty_registry() -> dict[str, Any]:
    return {
        "schema_version": PERSON_REGISTRY_SCHEMA_VERSION,
        "updated_at": utc_now_iso(),
        "persons": {},
    }


def _read_registry_unlocked(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return _empty_registry()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("persons"), dict):
            raw.setdefault("schema_version", PERSON_REGISTRY_SCHEMA_VERSION)
            return raw
    except Exception:
        pass
    return _empty_registry()


def _write_registry_unlocked(path: Path, data: dict[str, Any]) -> None:
    ensure_private_dir(path.parent)
    data["schema_version"] = PERSON_REGISTRY_SCHEMA_VERSION
    data["updated_at"] = utc_now_iso()
    tmp = path.with_suffix(f".json.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_shared_person_registry(shared_dir: Path | str | None = None) -> dict[str, Any]:
    """Read `<TWiN/Roshi-MCP>/shared/person_registry.json` safely."""
    path = get_person_registry_path(shared_dir)
    return _read_registry_unlocked(path)


def find_person_in_registry(
    registry: dict[str, Any],
    *,
    person_id: str = "",
    slug: str = "",
    display_name: str = "",
    aliases: list[str] | None = None,
) -> dict[str, Any] | None:
    """Resolve an existing shared person by `person_id`, exact `slug`, or normalized alias."""
    persons = registry.get("persons") or {}
    if person_id and person_id in persons:
        return persons[person_id]

    target_slugs: set[str] = set()
    if slug:
        target_slugs.add(make_slug(slug))
    if display_name:
        target_slugs.add(make_slug(display_name))
    for alias in aliases or []:
        if str(alias).strip():
            target_slugs.add(make_slug(str(alias)))

    if not target_slugs:
        return None

    for rec in persons.values():
        if not isinstance(rec, dict):
            continue
        rec_slugs = {make_slug(rec.get("slug") or rec.get("display_name") or "")}
        for a in rec.get("aliases") or []:
            if str(a).strip():
                rec_slugs.add(make_slug(str(a)))
        if target_slugs & rec_slugs:
            return rec
    return None


def upsert_shared_person(
    *,
    person_id: str = "",
    display_name: str,
    slug: str = "",
    aliases: list[str] | None = None,
    role: str = "",
    entity_type: str = "human",
    tags: list[str] | None = None,
    notes: str = "",
    consent_status: str = "consented",
    app_links: dict[str, str] | None = None,
    face_id_ref: dict[str, Any] | None = None,
    shared_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Atomically create or merge a person into `<TWiN/Roshi-MCP>/shared/person_registry.json`.

    Preserves `voice_id_ref` and any sibling metadata already written by `roshi-voice-id-mcp`.
    """
    path = get_person_registry_path(shared_dir)
    lock_path = path.with_suffix(".lock")
    now = utc_now_iso()

    with _file_lock(lock_path):
        reg = _read_registry_unlocked(path)
        existing = find_person_in_registry(
            reg,
            person_id=person_id,
            slug=slug,
            display_name=display_name,
            aliases=aliases,
        )
        if existing is None:
            resolved_slug = make_slug(slug or display_name)
            resolved_id = person_id.strip() or generate_person_id()
            rec: dict[str, Any] = {
                "person_id": resolved_id,
                "slug": resolved_slug,
                "display_name": display_name.strip(),
                "aliases": sorted({str(a).strip() for a in (aliases or []) if str(a).strip()}),
                "role": str(role or "").strip(),
                "entity_type": str(entity_type or "human").strip(),
                "tags": sorted({str(t).strip() for t in (tags or []) if str(t).strip()}),
                "notes": str(notes or "").strip(),
                "consent_status": str(consent_status or "consented").strip(),
                "app_links": dict(app_links or {}),
                "voice_id_ref": {"enrolled": False, "sample_count": 0, "engine_ids": [], "updated_at": ""},
                "face_id_ref": face_id_ref
                or {"enrolled": False, "sample_count": 0, "engine_ids": [], "updated_at": now},
                "created_at": now,
                "updated_at": now,
            }
            reg["persons"][resolved_id] = rec
        else:
            rec = dict(existing)
            if display_name.strip():
                rec["display_name"] = display_name.strip()
            if slug.strip():
                rec["slug"] = make_slug(slug)
            if aliases is not None:
                merged_aliases = sorted(
                    {str(a).strip() for a in (rec.get("aliases") or []) + list(aliases) if str(a).strip()}
                )
                rec["aliases"] = merged_aliases
            if role:
                rec["role"] = str(role).strip()
            if entity_type:
                rec["entity_type"] = str(entity_type).strip()
            if tags is not None:
                merged_tags = sorted({str(t).strip() for t in (rec.get("tags") or []) + list(tags) if str(t).strip()})
                rec["tags"] = merged_tags
            if notes:
                rec["notes"] = str(notes).strip()
            if consent_status:
                rec["consent_status"] = str(consent_status).strip()
            if app_links:
                merged_links = dict(rec.get("app_links") or {})
                merged_links.update({str(k): str(v) for k, v in app_links.items() if str(k).strip()})
                rec["app_links"] = merged_links
            rec.setdefault("voice_id_ref", {"enrolled": False, "sample_count": 0, "engine_ids": [], "updated_at": ""})
            if face_id_ref is not None:
                rec["face_id_ref"] = face_id_ref
            rec["updated_at"] = now
            reg["persons"][rec["person_id"]] = rec

        _write_registry_unlocked(path, reg)
        return rec


def remove_face_ref_from_shared_person(person_id: str, shared_dir: Path | str | None = None) -> None:
    """Clear `face_id_ref` when a person is deleted from Face ID (keeps record if Voice ID still holds it)."""
    path = get_person_registry_path(shared_dir)
    if not path.is_file():
        return
    lock_path = path.with_suffix(".lock")
    with _file_lock(lock_path):
        reg = _read_registry_unlocked(path)
        rec = reg.get("persons", {}).get(person_id)
        if not isinstance(rec, dict):
            return
        voice_enrolled = bool((rec.get("voice_id_ref") or {}).get("enrolled"))
        if voice_enrolled:
            rec["face_id_ref"] = {"enrolled": False, "sample_count": 0, "engine_ids": [], "updated_at": utc_now_iso()}
            rec["updated_at"] = utc_now_iso()
            reg["persons"][person_id] = rec
        else:
            reg["persons"].pop(person_id, None)
        _write_registry_unlocked(path, reg)


def sync_to_shared_speaker_rosters(
    person_labels: list[str],
    shared_dir: Path | str | None = None,
) -> Path | None:
    """Merge canonical face-enrolled display names into `<TWiN/Roshi-MCP>/shared/speaker_rosters.json`."""
    try:
        base = Path(shared_dir).expanduser().resolve() if shared_dir else get_shared_dir()
        ensure_private_dir(base)
        path = base / "speaker_rosters.json"
        lock_path = path.with_suffix(".lock")
        with _file_lock(lock_path):
            existing: dict[str, Any] = {}
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    existing = raw
                elif isinstance(raw, list):
                    existing = {"legacy": [str(x) for x in raw if str(x).strip()]}
            clean = sorted({str(x).strip() for x in person_labels if str(x).strip()})
            existing["roshi_face_id_mcp"] = clean
            tmp = path.with_suffix(f".json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        return path
    except Exception:
        return None
