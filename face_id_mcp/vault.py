"""Deduplicated SQLite FTS5 Faceprint Vault & Multi-Person Recognition Service.

Stores enrolled people, multi-angle L2-normalized face embeddings, content-addressed face
crops (SHA-256 + near-duplicate embedding deduplication), per-engine quality-weighted centroids,
connected app usage registry, and recognition audit history under `<TWiN/Roshi-MCP>/face-id/vault/`.

Synchronizes automatically with `<TWiN/Roshi-MCP>/shared/person_registry.json` (`roshi.person_registry.v1`)
so `roshi-face-id-mcp` and sibling `roshi-voice-id-mcp` share the exact same `person_id` across all apps.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    ensure_private_dir,
    get_shared_dir,
    get_state_dir,
    get_vault_dir,
    load_engine_settings,
)
from .face_engine import FaceRecognitionEngine, decode_image_input
from .person_registry import (
    generate_person_id,
    load_shared_person_registry,
    make_slug,
    remove_face_ref_from_shared_person,
    sync_to_shared_speaker_rosters,
    upsert_shared_person,
    utc_now_iso,
)
from .policy import is_app_blocked, is_person_blocked, load_policy
from .schema import (
    build_identity_envelope,
    normalize_consent_status,
    normalize_entity_type,
    similarity_to_confidence,
)


def _emb_to_bytes(vec: np.ndarray) -> bytes:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-8:
        arr = arr / norm
    return arr.astype(np.float32).tobytes()


def _bytes_to_emb(blob: bytes) -> np.ndarray:
    arr = np.frombuffer(blob, dtype=np.float32).copy()
    norm = float(np.linalg.norm(arr))
    if norm > 1e-8:
        arr = arr / norm
    return arr


class FaceIDVault:
    """Thread-safe deduplicated multi-person faceprint vault backed by SQLite FTS5."""

    def __init__(
        self,
        *,
        vault_dir: Path | str | None = None,
        state_dir: Path | str | None = None,
        shared_dir: Path | str | None = None,
    ) -> None:
        self.vault_dir = ensure_private_dir(get_vault_dir(vault_dir))
        self.state_dir = ensure_private_dir(get_state_dir(state_dir))
        self.shared_dir = ensure_private_dir(Path(shared_dir) if shared_dir else get_shared_dir())
        self.crops_dir = ensure_private_dir(self.vault_dir / "crops")
        self.db_path = self.vault_dir / "face_id.db"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=15.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL;")
        con.execute("PRAGMA foreign_keys=ON;")
        return con

    def _init_db(self) -> None:
        with self._lock, self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS persons (
                    person_id TEXT PRIMARY KEY,
                    slug TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL,
                    aliases_json TEXT NOT NULL DEFAULT '[]',
                    role TEXT NOT NULL DEFAULT '',
                    entity_type TEXT NOT NULL DEFAULT 'human',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    consent_status TEXT NOT NULL DEFAULT 'consented',
                    app_links_json TEXT NOT NULL DEFAULT '{}',
                    recognition_count INTEGER NOT NULL DEFAULT 0,
                    last_seen_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS face_samples (
                    sample_id TEXT PRIMARY KEY,
                    person_id TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
                    engine_id TEXT NOT NULL,
                    embedding_dim INTEGER NOT NULL,
                    embedding_blob BLOB NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    crop_sha256 TEXT NOT NULL,
                    crop_path TEXT NOT NULL DEFAULT '',
                    quality_score REAL NOT NULL DEFAULT 0.5,
                    source_app TEXT NOT NULL DEFAULT '',
                    source_apps_json TEXT NOT NULL DEFAULT '[]',
                    source_label TEXT NOT NULL DEFAULT '',
                    source_path TEXT NOT NULL DEFAULT '',
                    pose_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE(person_id, engine_id, source_sha256)
                );

                CREATE INDEX IF NOT EXISTS idx_face_samples_person ON face_samples(person_id, engine_id);
                CREATE INDEX IF NOT EXISTS idx_face_samples_crop_sha ON face_samples(crop_sha256);

                CREATE TABLE IF NOT EXISTS person_centroids (
                    person_id TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
                    engine_id TEXT NOT NULL,
                    embedding_dim INTEGER NOT NULL,
                    centroid_blob BLOB NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (person_id, engine_id)
                );

                CREATE TABLE IF NOT EXISTS connected_apps (
                    app_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    enroll_count INTEGER NOT NULL DEFAULT 0,
                    identify_count INTEGER NOT NULL DEFAULT 0,
                    verify_count INTEGER NOT NULL DEFAULT 0,
                    presence_count INTEGER NOT NULL DEFAULT 0,
                    last_seen_at TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS recognition_events (
                    event_id TEXT PRIMARY KEY,
                    timestamp_utc TEXT NOT NULL,
                    app_id TEXT NOT NULL DEFAULT '',
                    decision TEXT NOT NULL,
                    person_id TEXT NOT NULL DEFAULT '',
                    display_name TEXT NOT NULL DEFAULT '',
                    confidence REAL NOT NULL DEFAULT 0.0,
                    similarity REAL NOT NULL DEFAULT 0.0,
                    engine_id TEXT NOT NULL DEFAULT '',
                    face_count INTEGER NOT NULL DEFAULT 0,
                    source_type TEXT NOT NULL DEFAULT '',
                    summary_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_events_ts ON recognition_events(timestamp_utc DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS persons_fts USING fts5(
                    person_id UNINDEXED,
                    slug,
                    display_name,
                    aliases,
                    role,
                    tags,
                    notes
                );
                """
            )

    def _refresh_fts(self, con: sqlite3.Connection, person_id: str) -> None:
        con.execute("DELETE FROM persons_fts WHERE person_id = ?", (person_id,))
        row = con.execute("SELECT * FROM persons WHERE person_id = ?", (person_id,)).fetchone()
        if row is None:
            return
        aliases = " ".join(json.loads(row["aliases_json"] or "[]"))
        tags = " ".join(json.loads(row["tags_json"] or "[]"))
        con.execute(
            "INSERT INTO persons_fts(person_id, slug, display_name, aliases, role, tags, notes) VALUES (?,?,?,?,?,?,?)",
            (row["person_id"], row["slug"], row["display_name"], aliases, row["role"], tags, row["notes"]),
        )

    def _record_app_usage(self, con: sqlite3.Connection, app_id: str, column: str, display_name: str = "") -> None:
        clean = str(app_id or "").strip()
        if not clean:
            return
        now = utc_now_iso()
        con.execute(
            """
            INSERT INTO connected_apps(app_id, display_name, last_seen_at)
            VALUES (?, ?, ?)
            ON CONFLICT(app_id) DO UPDATE SET last_seen_at = excluded.last_seen_at
            """,
            (clean, display_name or clean, now),
        )
        if column in ("enroll_count", "identify_count", "verify_count", "presence_count"):
            con.execute(f"UPDATE connected_apps SET {column} = {column} + 1, last_seen_at = ? WHERE app_id = ?", (now, clean))

    def _recompute_centroid(self, con: sqlite3.Connection, person_id: str, engine_id: str) -> int:
        rows = con.execute(
            "SELECT embedding_blob, embedding_dim, quality_score FROM face_samples WHERE person_id = ? AND engine_id = ?",
            (person_id, engine_id),
        ).fetchall()
        if not rows:
            con.execute("DELETE FROM person_centroids WHERE person_id = ? AND engine_id = ?", (person_id, engine_id))
            return 0
        dim = int(rows[0]["embedding_dim"])
        acc = np.zeros(dim, dtype=np.float64)
        for r in rows:
            emb = _bytes_to_emb(r["embedding_blob"])
            w = max(0.15, float(r["quality_score"] or 0.5))
            acc += emb.astype(np.float64) * w
        centroid = _emb_to_bytes(acc.astype(np.float32))
        now = utc_now_iso()
        con.execute(
            """
            INSERT INTO person_centroids(person_id, engine_id, embedding_dim, centroid_blob, sample_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(person_id, engine_id) DO UPDATE SET
                embedding_dim = excluded.embedding_dim,
                centroid_blob = excluded.centroid_blob,
                sample_count = excluded.sample_count,
                updated_at = excluded.updated_at
            """,
            (person_id, engine_id, dim, centroid, len(rows), now),
        )
        return len(rows)

    def _sync_shared_person(self, con: sqlite3.Connection, person_id: str) -> None:
        settings = load_engine_settings(self.state_dir)
        if not settings.get("sync_shared_registry", True):
            return
        row = con.execute("SELECT * FROM persons WHERE person_id = ?", (person_id,)).fetchone()
        if row is None:
            return
        sample_rows = con.execute(
            "SELECT engine_id FROM face_samples WHERE person_id = ?", (person_id,)
        ).fetchall()
        engine_ids = sorted({str(r["engine_id"]) for r in sample_rows})
        upsert_shared_person(
            person_id=row["person_id"],
            display_name=row["display_name"],
            slug=row["slug"],
            aliases=json.loads(row["aliases_json"] or "[]"),
            role=row["role"],
            entity_type=row["entity_type"],
            tags=json.loads(row["tags_json"] or "[]"),
            notes=row["notes"],
            consent_status=row["consent_status"],
            app_links=json.loads(row["app_links_json"] or "{}"),
            face_id_ref={
                "enrolled": len(sample_rows) > 0,
                "sample_count": len(sample_rows),
                "engine_ids": engine_ids,
                "updated_at": utc_now_iso(),
            },
            shared_dir=self.shared_dir,
        )
        all_names = [
            f"{r['display_name']} ({r['role']})" if r["role"] else str(r["display_name"])
            for r in con.execute("SELECT display_name, role FROM persons ORDER BY display_name").fetchall()
        ]
        sync_to_shared_speaker_rosters(all_names, shared_dir=self.shared_dir)

    def _row_to_person_dict(
        self,
        con: sqlite3.Connection,
        row: sqlite3.Row,
        *,
        include_samples: bool = False,
        shared_map: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pid = row["person_id"]
        samples = con.execute(
            """
            SELECT sample_id, engine_id, embedding_dim, source_sha256, crop_sha256, crop_path,
                   quality_score, source_app, source_apps_json, source_label, source_path, pose_json, created_at
            FROM face_samples WHERE person_id = ? ORDER BY quality_score DESC, created_at DESC
            """,
            (pid,),
        ).fetchall()

        engines = sorted({str(s["engine_id"]) for s in samples})
        source_apps: set[str] = set()
        sample_list: list[dict[str, Any]] = []
        primary_sample_id = ""
        for idx, s in enumerate(samples):
            apps = json.loads(s["source_apps_json"] or "[]")
            for a in apps:
                if a:
                    source_apps.add(str(a))
            if s["source_app"]:
                source_apps.add(str(s["source_app"]))
            if idx == 0:
                primary_sample_id = s["sample_id"]
            if include_samples:
                sample_list.append(
                    {
                        "sample_id": s["sample_id"],
                        "engine_id": s["engine_id"],
                        "embedding_dim": int(s["embedding_dim"]),
                        "source_sha256": s["source_sha256"],
                        "crop_sha256": s["crop_sha256"],
                        "has_crop": bool(s["crop_path"] and Path(s["crop_path"]).is_file()),
                        "crop_url": f"/api/v1/samples/{s['sample_id']}/crop" if s["crop_path"] else "",
                        "quality_score": round(float(s["quality_score"]), 4),
                        "source_app": s["source_app"],
                        "source_apps": sorted({str(x) for x in apps if str(x).strip()}),
                        "source_label": s["source_label"],
                        "pose": json.loads(s["pose_json"] or "{}"),
                        "created_at": s["created_at"],
                    }
                )

        shared_rec = (shared_map or {}).get(pid) if shared_map is not None else None
        voice_ref = (shared_rec or {}).get("voice_id_ref") or {"enrolled": False, "sample_count": 0, "engine_ids": []}

        out: dict[str, Any] = {
            "person_id": pid,
            "slug": row["slug"],
            "display_name": row["display_name"],
            "aliases": json.loads(row["aliases_json"] or "[]"),
            "role": row["role"],
            "entity_type": row["entity_type"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "notes": row["notes"],
            "consent_status": row["consent_status"],
            "app_links": json.loads(row["app_links_json"] or "{}"),
            "sample_count": len(samples),
            "engine_ids": engines,
            "source_apps": sorted(source_apps),
            "primary_sample_id": primary_sample_id,
            "avatar_url": f"/api/v1/samples/{primary_sample_id}/crop" if primary_sample_id else "",
            "voice_id_ref": voice_ref,
            "recognition_count": int(row["recognition_count"] or 0),
            "last_seen_at": row["last_seen_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_samples:
            out["samples"] = sample_list
        return out

    def resolve_person_id(self, identifier: str) -> str | None:
        """Resolve a `person_id`, `slug`, `display_name`, or alias to canonical `person_id`."""
        raw = str(identifier or "").strip()
        if not raw:
            return None
        with self._lock, self._connect() as con:
            row = con.execute("SELECT person_id FROM persons WHERE person_id = ?", (raw,)).fetchone()
            if row:
                return str(row["person_id"])
            slug = make_slug(raw)
            row = con.execute("SELECT person_id FROM persons WHERE slug = ? OR lower(display_name) = lower(?)", (slug, raw)).fetchone()
            if row:
                return str(row["person_id"])
            for r in con.execute("SELECT person_id, aliases_json FROM persons").fetchall():
                aliases = [str(a).strip().lower() for a in json.loads(r["aliases_json"] or "[]")]
                if raw.lower() in aliases or slug in [make_slug(a) for a in aliases]:
                    return str(r["person_id"])
        return None

    def upsert_person(
        self,
        *,
        display_name: str,
        person_id: str = "",
        slug: str = "",
        aliases: list[str] | None = None,
        role: str = "",
        entity_type: str = "human",
        tags: list[str] | None = None,
        notes: str = "",
        consent_status: str = "consented",
        app_id: str = "",
        app_external_id: str = "",
        app_links: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Create or update a canonical person record, linking seamlessly with `roshi.person_registry.v1`."""
        clean_name = str(display_name or "").strip()
        if not clean_name and not person_id:
            raise ValueError("display_name is required when creating a new person.")

        now = utc_now_iso()
        with self._lock, self._connect() as con:
            existing_id = self.resolve_person_id(person_id) if person_id else None
            if not existing_id and slug:
                existing_id = self.resolve_person_id(slug)
            if not existing_id and clean_name:
                existing_id = self.resolve_person_id(clean_name)

            # Check shared registry for cross-MCP match (e.g., person already enrolled in roshi-voice-id-mcp!)
            shared_reg = load_shared_person_registry(self.shared_dir)
            shared_match = None
            if not existing_id:
                from .person_registry import find_person_in_registry

                shared_match = find_person_in_registry(
                    shared_reg,
                    person_id=person_id,
                    slug=slug,
                    display_name=clean_name,
                    aliases=aliases,
                )

            links_to_merge: dict[str, str] = dict(app_links or {})
            if app_id and app_external_id:
                links_to_merge[str(app_id).strip()] = str(app_external_id).strip()

            if existing_id:
                row = con.execute("SELECT * FROM persons WHERE person_id = ?", (existing_id,)).fetchone()
                cur_aliases = json.loads(row["aliases_json"] or "[]")
                cur_tags = json.loads(row["tags_json"] or "[]")
                cur_links = json.loads(row["app_links_json"] or "{}")

                new_aliases = sorted({str(a).strip() for a in cur_aliases + list(aliases or []) if str(a).strip()})
                new_tags = sorted({str(t).strip() for t in cur_tags + list(tags or []) if str(t).strip()})
                cur_links.update(links_to_merge)

                new_name = clean_name or row["display_name"]
                new_slug = make_slug(slug) if slug else row["slug"]
                new_role = role.strip() if role else row["role"]
                new_entity = normalize_entity_type(entity_type) if entity_type else row["entity_type"]
                new_notes = notes.strip() if notes else row["notes"]
                new_consent = normalize_consent_status(consent_status) if consent_status else row["consent_status"]

                con.execute(
                    """
                    UPDATE persons
                    SET slug=?, display_name=?, aliases_json=?, role=?, entity_type=?,
                        tags_json=?, notes=?, consent_status=?, app_links_json=?, updated_at=?
                    WHERE person_id=?
                    """,
                    (
                        new_slug,
                        new_name,
                        json.dumps(new_aliases, ensure_ascii=False),
                        new_role,
                        new_entity,
                        json.dumps(new_tags, ensure_ascii=False),
                        new_notes,
                        new_consent,
                        json.dumps(cur_links, ensure_ascii=False),
                        now,
                        existing_id,
                    ),
                )
                pid = existing_id
            else:
                if shared_match:
                    pid = str(shared_match["person_id"])
                    base_slug = str(shared_match.get("slug") or make_slug(slug or clean_name))
                    merged_aliases = sorted(
                        {str(a).strip() for a in (shared_match.get("aliases") or []) + list(aliases or []) if str(a).strip()}
                    )
                    merged_tags = sorted(
                        {str(t).strip() for t in (shared_match.get("tags") or []) + list(tags or []) if str(t).strip()}
                    )
                    merged_links = dict(shared_match.get("app_links") or {})
                    merged_links.update(links_to_merge)
                    resolved_role = role.strip() or str(shared_match.get("role") or "")
                    resolved_entity = normalize_entity_type(entity_type or shared_match.get("entity_type"))
                    resolved_notes = notes.strip() or str(shared_match.get("notes") or "")
                    resolved_consent = normalize_consent_status(consent_status or shared_match.get("consent_status"))
                    resolved_name = clean_name or str(shared_match.get("display_name") or base_slug)
                else:
                    pid = person_id.strip() if person_id.strip().startswith("per_") else generate_person_id()
                    base_slug = make_slug(slug or clean_name)
                    merged_aliases = sorted({str(a).strip() for a in (aliases or []) if str(a).strip()})
                    merged_tags = sorted({str(t).strip() for t in (tags or []) if str(t).strip()})
                    merged_links = links_to_merge
                    resolved_role = role.strip()
                    resolved_entity = normalize_entity_type(entity_type)
                    resolved_notes = notes.strip()
                    resolved_consent = normalize_consent_status(consent_status)
                    resolved_name = clean_name

                # Ensure slug uniqueness
                final_slug = base_slug
                suffix = 2
                while con.execute("SELECT 1 FROM persons WHERE slug = ?", (final_slug,)).fetchone():
                    final_slug = f"{base_slug}-{suffix}"
                    suffix += 1

                con.execute(
                    """
                    INSERT INTO persons(
                        person_id, slug, display_name, aliases_json, role, entity_type,
                        tags_json, notes, consent_status, app_links_json, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        pid,
                        final_slug,
                        resolved_name,
                        json.dumps(merged_aliases, ensure_ascii=False),
                        resolved_role,
                        resolved_entity,
                        json.dumps(merged_tags, ensure_ascii=False),
                        resolved_notes,
                        resolved_consent,
                        json.dumps(merged_links, ensure_ascii=False),
                        now,
                        now,
                    ),
                )

            self._refresh_fts(con, pid)
            if app_id:
                self._record_app_usage(con, app_id, "enroll_count")
            self._sync_shared_person(con, pid)
            row = con.execute("SELECT * FROM persons WHERE person_id = ?", (pid,)).fetchone()
            shared_map = load_shared_person_registry(self.shared_dir).get("persons") or {}
            return self._row_to_person_dict(con, row, include_samples=True, shared_map=shared_map)

    def sync_from_shared_registry(self) -> dict[str, Any]:
        """Pull persons enrolled in sibling MCPs (e.g., `roshi-voice-id-mcp`) into the local Face ID roster."""
        shared = load_shared_person_registry(self.shared_dir)
        persons = shared.get("persons") or {}
        imported = 0
        with self._lock, self._connect() as con:
            for pid, rec in persons.items():
                if not isinstance(rec, dict):
                    continue
                if con.execute("SELECT 1 FROM persons WHERE person_id = ?", (pid,)).fetchone():
                    continue
                name = str(rec.get("display_name") or "").strip()
                if not name:
                    continue
                slug = str(rec.get("slug") or make_slug(name))
                if con.execute("SELECT 1 FROM persons WHERE slug = ?", (slug,)).fetchone():
                    continue
                now = utc_now_iso()
                con.execute(
                    """
                    INSERT INTO persons(
                        person_id, slug, display_name, aliases_json, role, entity_type,
                        tags_json, notes, consent_status, app_links_json, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        pid,
                        slug,
                        name,
                        json.dumps(rec.get("aliases") or [], ensure_ascii=False),
                        str(rec.get("role") or ""),
                        normalize_entity_type(rec.get("entity_type")),
                        json.dumps(rec.get("tags") or [], ensure_ascii=False),
                        str(rec.get("notes") or ""),
                        normalize_consent_status(rec.get("consent_status")),
                        json.dumps(rec.get("app_links") or {}, ensure_ascii=False),
                        str(rec.get("created_at") or now),
                        now,
                    ),
                )
                self._refresh_fts(con, pid)
                imported += 1
        return {"imported_from_shared": imported, "shared_total": len(persons)}

    def list_persons(self, *, query: str = "", include_samples: bool = False, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            shared_map = load_shared_person_registry(self.shared_dir).get("persons") or {}
            q = str(query or "").strip()
            if q:
                safe_q = " ".join(f'"{tok}"*' for tok in q.replace('"', "").split() if tok)
                try:
                    rows = con.execute(
                        """
                        SELECT p.* FROM persons p
                        JOIN persons_fts f ON p.person_id = f.person_id
                        WHERE persons_fts MATCH ?
                        ORDER BY p.display_name COLLATE NOCASE ASC
                        LIMIT ?
                        """,
                        (safe_q, int(limit)),
                    ).fetchall()
                except sqlite3.OperationalError:
                    like = f"%{q}%"
                    rows = con.execute(
                        "SELECT * FROM persons WHERE display_name LIKE ? OR role LIKE ? OR slug LIKE ? ORDER BY display_name COLLATE NOCASE ASC LIMIT ?",
                        (like, like, like, int(limit)),
                    ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM persons ORDER BY display_name COLLATE NOCASE ASC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_person_dict(con, r, include_samples=include_samples, shared_map=shared_map) for r in rows]

    def get_person(self, identifier: str, *, include_samples: bool = True) -> dict[str, Any] | None:
        pid = self.resolve_person_id(identifier)
        if not pid:
            return None
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM persons WHERE person_id = ?", (pid,)).fetchone()
            if not row:
                return None
            shared_map = load_shared_person_registry(self.shared_dir).get("persons") or {}
            return self._row_to_person_dict(con, row, include_samples=include_samples, shared_map=shared_map)

    def delete_person(self, identifier: str) -> dict[str, Any]:
        pid = self.resolve_person_id(identifier)
        if not pid:
            return {"deleted": False, "error": f"Person not found: {identifier}"}
        with self._lock, self._connect() as con:
            row = con.execute("SELECT display_name FROM persons WHERE person_id = ?", (pid,)).fetchone()
            name = str(row["display_name"]) if row else pid
            crops = [r["crop_path"] for r in con.execute("SELECT crop_path FROM face_samples WHERE person_id = ?", (pid,)).fetchall()]
            con.execute("DELETE FROM persons WHERE person_id = ?", (pid,))
            con.execute("DELETE FROM persons_fts WHERE person_id = ?", (pid,))
            # Clean up unreferenced crop files
            for cp in crops:
                if cp and not con.execute("SELECT 1 FROM face_samples WHERE crop_path = ?", (cp,)).fetchone():
                    try:
                        Path(cp).unlink(missing_ok=True)
                    except OSError:
                        pass
        remove_face_ref_from_shared_person(pid, shared_dir=self.shared_dir)
        return {"deleted": True, "person_id": pid, "display_name": name}

    def delete_sample(self, sample_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM face_samples WHERE sample_id = ?", (sample_id,)).fetchone()
            if not row:
                return {"deleted": False, "error": f"Sample not found: {sample_id}"}
            pid = str(row["person_id"])
            eng = str(row["engine_id"])
            cp = str(row["crop_path"] or "")
            con.execute("DELETE FROM face_samples WHERE sample_id = ?", (sample_id,))
            remaining = self._recompute_centroid(con, pid, eng)
            if cp and not con.execute("SELECT 1 FROM face_samples WHERE crop_path = ?", (cp,)).fetchone():
                try:
                    Path(cp).unlink(missing_ok=True)
                except OSError:
                    pass
            self._sync_shared_person(con, pid)
            return {"deleted": True, "sample_id": sample_id, "person_id": pid, "remaining_samples": remaining}

    def get_sample_crop_path(self, sample_id: str) -> Path | None:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT crop_path FROM face_samples WHERE sample_id = ?", (sample_id,)).fetchone()
            if row and row["crop_path"]:
                p = Path(row["crop_path"])
                if p.is_file():
                    return p
        return None

    def merge_people(self, *, source_identifier: str, target_identifier: str) -> dict[str, Any]:
        """Merge duplicate person `source` into `target`, deduplicating face samples and updating shared registry."""
        src_id = self.resolve_person_id(source_identifier)
        tgt_id = self.resolve_person_id(target_identifier)
        if not src_id or not tgt_id:
            raise ValueError("Both source and target persons must exist.")
        if src_id == tgt_id:
            raise ValueError("Source and target persons are the same.")

        with self._lock, self._connect() as con:
            src = con.execute("SELECT * FROM persons WHERE person_id = ?", (src_id,)).fetchone()
            tgt = con.execute("SELECT * FROM persons WHERE person_id = ?", (tgt_id,)).fetchone()
            merged_aliases = sorted(
                {
                    str(a).strip()
                    for a in json.loads(tgt["aliases_json"] or "[]")
                    + json.loads(src["aliases_json"] or "[]")
                    + [src["display_name"]]
                    if str(a).strip() and str(a).strip().lower() != str(tgt["display_name"]).strip().lower()
                }
            )
            merged_tags = sorted(
                {str(t).strip() for t in json.loads(tgt["tags_json"] or "[]") + json.loads(src["tags_json"] or "[]") if str(t).strip()}
            )
            merged_links = dict(json.loads(src["app_links_json"] or "{}"))
            merged_links.update(json.loads(tgt["app_links_json"] or "{}"))

            moved = 0
            deduped = 0
            engines_touched: set[str] = set()
            for s in con.execute("SELECT * FROM face_samples WHERE person_id = ?", (src_id,)).fetchall():
                engines_touched.add(str(s["engine_id"]))
                exists = con.execute(
                    "SELECT sample_id, source_apps_json FROM face_samples WHERE person_id = ? AND engine_id = ? AND source_sha256 = ?",
                    (tgt_id, s["engine_id"], s["source_sha256"]),
                ).fetchone()
                if exists:
                    apps = sorted(
                        set(json.loads(exists["source_apps_json"] or "[]")) | set(json.loads(s["source_apps_json"] or "[]"))
                    )
                    con.execute("UPDATE face_samples SET source_apps_json = ? WHERE sample_id = ?", (json.dumps(apps), exists["sample_id"]))
                    deduped += 1
                else:
                    con.execute("UPDATE face_samples SET person_id = ? WHERE sample_id = ?", (tgt_id, s["sample_id"]))
                    moved += 1

            con.execute(
                """
                UPDATE persons SET aliases_json=?, tags_json=?, app_links_json=?,
                    recognition_count = recognition_count + ?, updated_at=?
                WHERE person_id=?
                """,
                (
                    json.dumps(merged_aliases, ensure_ascii=False),
                    json.dumps(merged_tags, ensure_ascii=False),
                    json.dumps(merged_links, ensure_ascii=False),
                    int(src["recognition_count"] or 0),
                    utc_now_iso(),
                    tgt_id,
                ),
            )
            con.execute("DELETE FROM persons WHERE person_id = ?", (src_id,))
            con.execute("DELETE FROM persons_fts WHERE person_id = ?", (src_id,))
            for eng in engines_touched:
                self._recompute_centroid(con, tgt_id, eng)
            self._refresh_fts(con, tgt_id)
            self._sync_shared_person(con, tgt_id)
        remove_face_ref_from_shared_person(src_id, shared_dir=self.shared_dir)
        return {
            "merged": True,
            "source_person_id": src_id,
            "target_person_id": tgt_id,
            "samples_moved": moved,
            "samples_deduplicated": deduped,
            "person": self.get_person(tgt_id),
        }

    def enroll_extracted_face(
        self,
        *,
        person: dict[str, Any],
        extracted_face: dict[str, Any],
        source_sha256: str,
        app_id: str = "",
        source_label: str = "",
        source_path: str = "",
        force_keep: bool = False,
    ) -> dict[str, Any]:
        """Store one extracted face embedding with exact SHA-256 + near-duplicate embedding deduplication."""
        pid = str(person["person_id"])
        eng = str(extracted_face["engine_id"])
        emb = np.asarray(extracted_face["embedding"], dtype=np.float32)
        dim = int(extracted_face["embedding_dim"])
        crop_sha = str(extracted_face.get("crop_sha256") or source_sha256)
        quality = float(extracted_face.get("quality_score") or 0.5)
        pose = extracted_face.get("pose") or {}
        crop_jpeg: bytes = extracted_face.get("crop_jpeg") or b""

        settings = load_engine_settings(self.state_dir)
        pol = load_policy(self.state_dir)
        near_dup_thr = float(settings.get("near_duplicate_threshold", 0.985))
        store_crops = bool(pol.get("store_face_crops", True) and settings.get("store_face_crops", True))
        clean_app = str(app_id or "studio").strip()

        def _save_crop() -> str:
            if not store_crops or not crop_jpeg:
                return ""
            sub = ensure_private_dir(self.crops_dir / crop_sha[:2])
            dest = sub / f"{crop_sha}.jpg"
            if not dest.is_file():
                tmp = dest.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_bytes(crop_jpeg)
                os.replace(tmp, dest)
            return str(dest)

        with self._lock, self._connect() as con:
            # 1. Exact SHA-256 source OR crop deduplication
            exact = con.execute(
                """
                SELECT sample_id, source_apps_json, quality_score FROM face_samples
                WHERE person_id = ? AND engine_id = ? AND (source_sha256 = ? OR crop_sha256 = ?)
                LIMIT 1
                """,
                (pid, eng, source_sha256, crop_sha),
            ).fetchone()
            if exact:
                apps = sorted({str(x) for x in json.loads(exact["source_apps_json"] or "[]") + [clean_app] if str(x).strip()})
                con.execute("UPDATE face_samples SET source_apps_json = ? WHERE sample_id = ?", (json.dumps(apps), exact["sample_id"]))
                self._record_app_usage(con, clean_app, "enroll_count")
                return {
                    "enrolled": False,
                    "deduplicated": True,
                    "dedup_reason": "sha256_match",
                    "sample_id": exact["sample_id"],
                    "person_id": pid,
                    "quality_score": round(float(exact["quality_score"]), 4),
                    "source_apps": apps,
                }

            # 2. Near-duplicate embedding deduplication (keeps diverse angles, upgrades sharper frame)
            if not force_keep:
                existing_rows = con.execute(
                    "SELECT sample_id, embedding_blob, quality_score, source_apps_json FROM face_samples WHERE person_id = ? AND engine_id = ?",
                    (pid, eng),
                ).fetchall()
                for er in existing_rows:
                    sim = float(np.dot(emb, _bytes_to_emb(er["embedding_blob"])))
                    if sim >= near_dup_thr:
                        apps = sorted({str(x) for x in json.loads(er["source_apps_json"] or "[]") + [clean_app] if str(x).strip()})
                        if quality > float(er["quality_score"]) + 0.03:
                            crop_path = _save_crop()
                            con.execute(
                                """
                                UPDATE face_samples
                                SET embedding_blob=?, crop_sha256=?, crop_path=?, quality_score=?, source_apps_json=?
                                WHERE sample_id=?
                                """,
                                (_emb_to_bytes(emb), crop_sha, crop_path, quality, json.dumps(apps), er["sample_id"]),
                            )
                            self._recompute_centroid(con, pid, eng)
                        else:
                            con.execute(
                                "UPDATE face_samples SET source_apps_json = ? WHERE sample_id = ?",
                                (json.dumps(apps), er["sample_id"]),
                            )
                        self._record_app_usage(con, clean_app, "enroll_count")
                        return {
                            "enrolled": False,
                            "deduplicated": True,
                            "dedup_reason": "embedding_near_duplicate",
                            "similarity_to_existing": round(sim, 4),
                            "sample_id": er["sample_id"],
                            "person_id": pid,
                            "quality_score": round(max(quality, float(er["quality_score"])), 4),
                            "source_apps": apps,
                        }

            # 3. Insert new deduplicated sample
            sample_id = f"smp_{uuid.uuid4().hex[:12]}"
            crop_path = _save_crop()
            now = utc_now_iso()
            apps = [clean_app] if clean_app else []
            con.execute(
                """
                INSERT INTO face_samples(
                    sample_id, person_id, engine_id, embedding_dim, embedding_blob,
                    source_sha256, crop_sha256, crop_path, quality_score,
                    source_app, source_apps_json, source_label, source_path, pose_json, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    sample_id,
                    pid,
                    eng,
                    dim,
                    _emb_to_bytes(emb),
                    source_sha256,
                    crop_sha,
                    crop_path,
                    quality,
                    clean_app,
                    json.dumps(apps),
                    str(source_label or ""),
                    str(source_path or ""),
                    json.dumps(pose),
                    now,
                ),
            )
            sample_count = self._recompute_centroid(con, pid, eng)
            self._record_app_usage(con, clean_app, "enroll_count")
            self._sync_shared_person(con, pid)
            return {
                "enrolled": True,
                "deduplicated": False,
                "sample_id": sample_id,
                "person_id": pid,
                "engine_id": eng,
                "quality_score": round(quality, 4),
                "sample_count": sample_count,
                "crop_url": f"/api/v1/samples/{sample_id}/crop" if crop_path else "",
            }

    def match_embedding(
        self,
        *,
        embedding: np.ndarray,
        engine_id: str,
        face_signals: dict[str, Any],
        app_id: str = "",
        session_id: str = "",
        source_sha256: str = "",
        candidate_person_ids: list[str] | None = None,
        threshold: float | None = None,
        top_k: int = 5,
        record_event: bool = False,
    ) -> dict[str, Any]:
        """Match one face embedding against all enrolled people using Hybrid Centroid + Best-Prototype scoring."""
        if is_app_blocked(app_id, self.state_dir):
            raise PermissionError(f"App `{app_id}` is blocked by local privacy_policy.json.")

        settings = load_engine_settings(self.state_dir)
        pol = load_policy(self.state_dir)
        thr = float(threshold if threshold is not None else settings.get("match_threshold", 0.40))
        amb_margin = float(settings.get("ambiguity_margin", 0.04))
        require_consent = bool(pol.get("require_consent_to_identify", True))

        query = np.asarray(embedding, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(query))
        if norm > 1e-8:
            query = query / norm

        cand_filter = set(candidate_person_ids or [])

        with self._lock, self._connect() as con:
            centroids = con.execute(
                """
                SELECT c.person_id, c.centroid_blob, c.sample_count,
                       p.slug, p.display_name, p.role, p.entity_type, p.consent_status, p.app_links_json
                FROM person_centroids c
                JOIN persons p ON p.person_id = c.person_id
                WHERE c.engine_id = ?
                """,
                (engine_id,),
            ).fetchall()

            scored: list[dict[str, Any]] = []
            for row in centroids:
                pid = str(row["person_id"])
                if cand_filter and pid not in cand_filter:
                    continue
                if is_person_blocked(pid, self.state_dir):
                    continue
                if require_consent and str(row["consent_status"]) in ("revoked", "restricted"):
                    continue

                c_vec = _bytes_to_emb(row["centroid_blob"])
                if c_vec.shape != query.shape:
                    continue
                sim_centroid = float(np.dot(query, c_vec))

                # Best-prototype score across all enrolled angles/lighting samples
                s_rows = con.execute(
                    "SELECT embedding_blob FROM face_samples WHERE person_id = ? AND engine_id = ?",
                    (pid, engine_id),
                ).fetchall()
                sim_proto = max((float(np.dot(query, _bytes_to_emb(sr["embedding_blob"]))) for sr in s_rows), default=sim_centroid)

                combined = round(0.55 * sim_centroid + 0.45 * sim_proto, 4)
                scored.append(
                    {
                        "person_id": pid,
                        "slug": row["slug"],
                        "display_name": row["display_name"],
                        "role": row["role"],
                        "entity_type": row["entity_type"],
                        "similarity": combined,
                        "centroid_similarity": round(sim_centroid, 4),
                        "best_sample_similarity": round(sim_proto, 4),
                        "sample_count": int(row["sample_count"]),
                        "app_links": json.loads(row["app_links_json"] or "{}"),
                    }
                )

            scored.sort(key=lambda x: x["similarity"], reverse=True)
            top = scored[: max(1, int(top_k))]

            for idx, item in enumerate(top):
                next_sim = top[idx + 1]["similarity"] if idx + 1 < len(top) else (thr - 0.1)
                item["confidence"] = similarity_to_confidence(item["similarity"], thr, item["similarity"] - next_sim)

            decision = "unknown"
            if top:
                best = top[0]
                if best["similarity"] >= thr:
                    if len(top) >= 2 and top[1]["similarity"] >= thr and (best["similarity"] - top[1]["similarity"]) < amb_margin:
                        decision = "ambiguous"
                    else:
                        decision = "matched"

            env = build_identity_envelope(
                decision=decision,
                engine_id=engine_id,
                embedding_dim=int(query.shape[0]),
                threshold=thr,
                candidates=top,
                face_signals=face_signals,
                app_id=app_id,
                session_id=session_id,
                source_sha256=source_sha256,
            )

            if record_event:
                self._record_app_usage(con, app_id or "studio", "identify_count")
                now = utc_now_iso()
                if decision == "matched" and env["person_id"]:
                    con.execute(
                        "UPDATE persons SET recognition_count = recognition_count + 1, last_seen_at = ? WHERE person_id = ?",
                        (now, env["person_id"]),
                    )
                con.execute(
                    """
                    INSERT INTO recognition_events(
                        event_id, timestamp_utc, app_id, decision, person_id, display_name,
                        confidence, similarity, engine_id, face_count, source_type, summary_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        f"evt_{uuid.uuid4().hex[:12]}",
                        now,
                        app_id or "studio",
                        decision,
                        env["person_id"],
                        env["display_name"],
                        env["confidence"],
                        env["similarity"],
                        engine_id,
                        1,
                        "identify",
                        json.dumps({"margin": env["margin"], "quality": face_signals.get("quality_score")}, ensure_ascii=False),
                    ),
                )
            return env

    def identify_bgr(
        self,
        bgr: np.ndarray,
        *,
        engine: FaceRecognitionEngine,
        source_sha256: str = "",
        app_id: str = "",
        session_id: str = "",
        candidate_person_ids: list[str] | None = None,
        threshold: float | None = None,
        max_faces: int = 16,
        allow_whole_image_fallback: bool = False,
        record_event: bool = True,
    ) -> dict[str, Any]:
        """Detect & identify ALL faces in a single BGR image/frame."""
        extracted = engine.extract_faces(
            bgr,
            max_faces=max_faces,
            allow_whole_image_fallback=allow_whole_image_fallback,
        )
        envelopes: list[dict[str, Any]] = []
        for f in extracted:
            signals = {
                "bbox_px": f["bbox_px"],
                "bbox_norm": f["bbox_norm"],
                "face_height_ratio": f["face_height_ratio"],
                "detection_score": f["detection_score"],
                "landmarks_5pt": f["landmarks_5pt"],
                "quality_score": f["quality_score"],
                "pose": f["pose"],
                "gaze_on_screen": f["gaze_on_screen"],
                "distance_estimate": f["distance_estimate"],
                "suggested_volume_pct": f["suggested_volume_pct"],
            }
            env = self.match_embedding(
                embedding=f["embedding"],
                engine_id=f["engine_id"],
                face_signals=signals,
                app_id=app_id,
                session_id=session_id,
                source_sha256=source_sha256,
                candidate_person_ids=candidate_person_ids,
                threshold=threshold,
                record_event=record_event,
            )
            envelopes.append(env)

        recognized = [e for e in envelopes if e["decision"] == "matched"]
        return {
            "ok": True,
            "schema_version": "roshi.identity.v1",
            "modality": "face",
            "engine_id": engine.engine_id,
            "face_count": len(envelopes),
            "recognized_count": len(recognized),
            "unknown_count": len(envelopes) - len(recognized),
            "recognized_people": [
                {
                    "person_id": e["person_id"],
                    "slug": e["slug"],
                    "display_name": e["display_name"],
                    "role": e["role"],
                    "confidence": e["confidence"],
                    "similarity": e["similarity"],
                    "app_links": e["app_links"],
                }
                for e in recognized
            ],
            "faces": envelopes,
            "timestamp_utc": utc_now_iso(),
        }

    def verify_person(
        self,
        *,
        bgr: np.ndarray,
        person_identifier: str,
        engine: FaceRecognitionEngine,
        source_sha256: str = "",
        app_id: str = "",
        threshold: float | None = None,
        allow_whole_image_fallback: bool = False,
    ) -> dict[str, Any]:
        """1:1 verification: check whether any face in the image belongs to `person_identifier`."""
        pid = self.resolve_person_id(person_identifier)
        if not pid:
            raise ValueError(f"Person not found: {person_identifier}")
        settings = load_engine_settings(self.state_dir)
        thr = float(threshold if threshold is not None else settings.get("verify_threshold", 0.44))

        res = self.identify_bgr(
            bgr,
            engine=engine,
            source_sha256=source_sha256,
            app_id=app_id,
            candidate_person_ids=[pid],
            threshold=thr,
            allow_whole_image_fallback=allow_whole_image_fallback,
            record_event=False,
        )
        with self._lock, self._connect() as con:
            self._record_app_usage(con, app_id or "studio", "verify_count")

        faces = res.get("faces") or []
        best_face = max(faces, key=lambda x: float(x.get("similarity") or 0.0)) if faces else None
        verified = bool(best_face and best_face.get("decision") == "matched" and best_face.get("person_id") == pid)
        person = self.get_person(pid, include_samples=False)
        return {
            "ok": True,
            "verified": verified,
            "person_id": pid,
            "display_name": (person or {}).get("display_name", ""),
            "similarity": float(best_face.get("similarity") or 0.0) if best_face else 0.0,
            "confidence": float(best_face.get("confidence") or 0.0) if best_face else 0.0,
            "threshold": thr,
            "face_count": len(faces),
            "engine_id": engine.engine_id,
            "best_face": best_face,
            "timestamp_utc": utc_now_iso(),
        }

    def list_connected_apps(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            rows = con.execute("SELECT * FROM connected_apps ORDER BY last_seen_at DESC").fetchall()
            return [
                {
                    "app_id": r["app_id"],
                    "display_name": r["display_name"],
                    "enroll_count": int(r["enroll_count"]),
                    "identify_count": int(r["identify_count"]),
                    "verify_count": int(r["verify_count"]),
                    "presence_count": int(r["presence_count"]),
                    "last_seen_at": r["last_seen_at"],
                }
                for r in rows
            ]

    def list_recent_events(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            rows = con.execute(
                "SELECT * FROM recognition_events ORDER BY timestamp_utc DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [
                {
                    "event_id": r["event_id"],
                    "timestamp_utc": r["timestamp_utc"],
                    "app_id": r["app_id"],
                    "decision": r["decision"],
                    "person_id": r["person_id"],
                    "display_name": r["display_name"],
                    "confidence": float(r["confidence"]),
                    "similarity": float(r["similarity"]),
                    "engine_id": r["engine_id"],
                    "face_count": int(r["face_count"]),
                    "source_type": r["source_type"],
                }
                for r in rows
            ]

    def get_stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as con:
            persons = int(con.execute("SELECT COUNT(*) FROM persons").fetchone()[0])
            enrolled_persons = int(con.execute("SELECT COUNT(DISTINCT person_id) FROM face_samples").fetchone()[0])
            samples = int(con.execute("SELECT COUNT(*) FROM face_samples").fetchone()[0])
            apps = int(con.execute("SELECT COUNT(*) FROM connected_apps").fetchone()[0])
            events = int(con.execute("SELECT COUNT(*) FROM recognition_events").fetchone()[0])
        return {
            "vault_db": str(self.db_path),
            "persons_total": persons,
            "persons_with_faceprints": enrolled_persons,
            "face_samples_total": samples,
            "connected_apps_total": apps,
            "recognition_events_total": events,
        }

    def export_faceprint_pack(self, *, output_path: Path | str, include_embeddings: bool = True) -> dict[str, Any]:
        """Export portable SHA-256 verified JSON pack of persons + faceprints (zero raw photo bloat)."""
        dest = Path(output_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as con:
            persons_data = []
            for p in con.execute("SELECT * FROM persons ORDER BY display_name").fetchall():
                item = self._row_to_person_dict(con, p, include_samples=False)
                if include_embeddings:
                    s_rows = con.execute("SELECT * FROM face_samples WHERE person_id = ?", (p["person_id"],)).fetchall()
                    item["samples"] = [
                        {
                            "sample_id": s["sample_id"],
                            "engine_id": s["engine_id"],
                            "embedding_dim": int(s["embedding_dim"]),
                            "embedding": _bytes_to_emb(s["embedding_blob"]).tolist(),
                            "source_sha256": s["source_sha256"],
                            "crop_sha256": s["crop_sha256"],
                            "quality_score": float(s["quality_score"]),
                            "source_app": s["source_app"],
                            "source_apps": json.loads(s["source_apps_json"] or "[]"),
                            "source_label": s["source_label"],
                            "pose": json.loads(s["pose_json"] or "{}"),
                            "created_at": s["created_at"],
                        }
                        for s in s_rows
                    ]
                persons_data.append(item)

        payload = {
            "schema_version": "roshi.faceid_pack.v1",
            "exported_at": utc_now_iso(),
            "person_count": len(persons_data),
            "persons": persons_data,
        }
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        dest.write_bytes(raw)
        return {
            "exported": True,
            "output_path": str(dest),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "person_count": len(persons_data),
            "size_bytes": len(raw),
        }

    def import_faceprint_pack(self, *, input_path: Path | str, app_id: str = "import_pack") -> dict[str, Any]:
        """Import a portable `roshi.faceid_pack.v1` JSON pack with automatic deduplication."""
        src = Path(input_path).expanduser().resolve()
        data = json.loads(src.read_text(encoding="utf-8"))
        persons_imported = 0
        samples_imported = 0
        samples_deduped = 0
        for p in data.get("persons") or []:
            person = self.upsert_person(
                person_id=p.get("person_id", ""),
                display_name=p.get("display_name", "Unknown"),
                slug=p.get("slug", ""),
                aliases=p.get("aliases"),
                role=p.get("role", ""),
                entity_type=p.get("entity_type", "human"),
                tags=p.get("tags"),
                notes=p.get("notes", ""),
                consent_status=p.get("consent_status", "consented"),
                app_links=p.get("app_links"),
            )
            persons_imported += 1
            for s in p.get("samples") or []:
                emb = np.array(s["embedding"], dtype=np.float32)
                res = self.enroll_extracted_face(
                    person=person,
                    extracted_face={
                        "engine_id": s["engine_id"],
                        "embedding": emb,
                        "embedding_dim": len(emb),
                        "crop_sha256": s.get("crop_sha256") or s.get("source_sha256", ""),
                        "quality_score": float(s.get("quality_score", 0.5)),
                        "pose": s.get("pose") or {},
                        "crop_jpeg": b"",
                    },
                    source_sha256=str(s.get("source_sha256") or hashlib.sha256(emb.tobytes()).hexdigest()),
                    app_id=app_id,
                    source_label=str(s.get("source_label") or "imported"),
                )
                if res.get("enrolled"):
                    samples_imported += 1
                else:
                    samples_deduped += 1
        return {
            "imported": True,
            "persons_processed": persons_imported,
            "samples_imported": samples_imported,
            "samples_deduplicated": samples_deduped,
        }
