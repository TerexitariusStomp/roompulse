"""SQLite catalog, publication queue, and hash-chained local audit log."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from typing import Any

from .artifacts import SignedArtifact, canonical_json

STORE_SCHEMA_VERSION = 2


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def synchronized(method):
    """Serialize access to the shared SQLite connection used by local services."""

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            try:
                return method(self, *args, **kwargs)
            finally:
                secure_files = getattr(self, "_secure_sqlite_files", None)
                if secure_files is not None:
                    secure_files()

    return wrapper


class NodeStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._init_schema()
        self._secure_sqlite_files()


    def _secure_sqlite_files(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            try:
                candidate = Path(str(self.path) + suffix)
                if candidate.exists():
                    os.chmod(candidate, 0o600)
            except OSError:
                pass

    @synchronized
    def close(self) -> None:
        self.db.close()

    def _init_schema(self) -> None:
        self.db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS artifacts (
              artifact_id TEXT PRIMARY KEY,
              artifact_type TEXT NOT NULL,
              created_bucket TEXT NOT NULL,
              publisher_pubkey TEXT NOT NULL,
              license TEXT NOT NULL,
              status TEXT NOT NULL,
              artifact_json TEXT NOT NULL,
              added_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS publish_queue (
              artifact_id TEXT PRIMARY KEY REFERENCES artifacts(artifact_id),
              status TEXT NOT NULL,
              queued_at TEXT NOT NULL,
              last_error TEXT
            );
            CREATE TABLE IF NOT EXISTS control_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              at TEXT NOT NULL,
              reward REAL,
              event_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_log (
              seq INTEGER PRIMARY KEY AUTOINCREMENT,
              at TEXT NOT NULL,
              actor TEXT NOT NULL,
              action TEXT NOT NULL,
              artifact_id TEXT,
              payload_json TEXT NOT NULL,
              prev_hash TEXT NOT NULL,
              entry_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS node_state (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            """
        )
        try:
            self.db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS catalog_fts USING fts5(artifact_id UNINDEXED, body)"
            )
            self.fts_enabled = True
        except sqlite3.DatabaseError:
            self.fts_enabled = False
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version in {0, 1}:
            self.db.execute(f"PRAGMA user_version={STORE_SCHEMA_VERSION}")
        elif version != STORE_SCHEMA_VERSION:
            raise RuntimeError(f"unsupported RoomPulse store schema version: {version}")
        self.db.commit()


    @synchronized
    def backup_to(self, destination: str | Path) -> Path:
        """Create a consistent owner-only SQLite backup at a path that must not already exist."""
        target = Path(destination)
        if target.exists():
            raise FileExistsError(f"backup destination already exists: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(target.parent, 0o700)
        except OSError:
            pass
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        connection = None
        try:
            connection = sqlite3.connect(target)
            self.db.backup(connection)
        except Exception:
            if connection is not None:
                connection.close()
            target.unlink(missing_ok=True)
            raise
        connection.close()
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return target

    @synchronized
    def catalog_counts(self) -> dict[str, int]:
        rows = self.db.execute("SELECT status, COUNT(*) AS count FROM artifacts GROUP BY status").fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    @synchronized
    def queue_counts(self) -> dict[str, int]:
        rows = self.db.execute("SELECT status, COUNT(*) AS count FROM publish_queue GROUP BY status").fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}


    @synchronized
    def set_node_state(self, key: str, value: str) -> None:
        if not key or len(key) > 120 or len(value) > 1000:
            raise ValueError("node state keys/values must be bounded")
        with self.db:
            self.db.execute(
                """
                INSERT INTO node_state(key,value,updated_at) VALUES (?,?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, value, utc_now()),
            )

    @synchronized
    def get_node_state(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM node_state WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    @synchronized
    def ping(self) -> bool:
        row = self.db.execute("SELECT 1").fetchone()
        return row is not None and row[0] == 1

    @synchronized
    def schema_version(self) -> int:
        return int(self.db.execute("PRAGMA user_version").fetchone()[0])

    @synchronized
    def upsert_artifact(self, artifact: SignedArtifact, status: str) -> None:
        existing_status = self.artifact_status(artifact.artifact_id)
        if existing_status == "revoked" and status != "revoked":
            raise ValueError("revoked artifact status is terminal")
        artifact_json = artifact.to_json_bytes().decode("utf-8")
        with self.db:
            self.db.execute(
                """
                INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(artifact_id) DO UPDATE SET
                  status=excluded.status, artifact_json=excluded.artifact_json
                """,
                (
                    artifact.artifact_id,
                    artifact.content.artifact_type,
                    artifact.content.created_bucket,
                    artifact.content.publisher_pubkey,
                    artifact.content.license,
                    status,
                    artifact_json,
                    utc_now(),
                ),
            )
            if self.fts_enabled:
                self.db.execute("DELETE FROM catalog_fts WHERE artifact_id=?", (artifact.artifact_id,))
                body = json.dumps(artifact.content.payload, sort_keys=True)
                self.db.execute(
                    "INSERT INTO catalog_fts(artifact_id, body) VALUES (?,?)",
                    (artifact.artifact_id, body),
                )

    @synchronized
    def artifacts_of_type(self, artifact_type: str) -> list[SignedArtifact]:
        rows = self.db.execute(
            "SELECT artifact_json FROM artifacts WHERE artifact_type=?", (artifact_type,)
        ).fetchall()
        return [SignedArtifact.from_json_bytes(row["artifact_json"].encode("utf-8")) for row in rows]

    @synchronized
    def get_artifact(self, artifact_id: str) -> SignedArtifact | None:
        row = self.db.execute(
            "SELECT artifact_json FROM artifacts WHERE artifact_id=?", (artifact_id,)
        ).fetchone()
        if not row:
            return None
        return SignedArtifact.from_json_bytes(row["artifact_json"].encode("utf-8"))

    @synchronized
    def artifact_status(self, artifact_id: str) -> str | None:
        row = self.db.execute(
            "SELECT status FROM artifacts WHERE artifact_id=?", (artifact_id,)
        ).fetchone()
        return None if row is None else row["status"]

    @synchronized
    def search(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        if query and self.fts_enabled:
            fts_query = "\"" + query.replace("\"", "\"\"") + "\""
            rows = self.db.execute(
                """
                SELECT a.artifact_id,a.artifact_type,a.created_bucket,a.publisher_pubkey,a.status,a.license
                FROM artifacts a JOIN catalog_fts f ON a.artifact_id=f.artifact_id
                WHERE catalog_fts MATCH ? ORDER BY a.added_at DESC LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
        elif query:
            rows = self.db.execute(
                """
                SELECT artifact_id,artifact_type,created_bucket,publisher_pubkey,status,license
                FROM artifacts WHERE artifact_json LIKE ? ORDER BY added_at DESC LIMIT ?
                """,
                (f"%{query}%", limit),
            ).fetchall()
        else:
            rows = self.db.execute(
                """
                SELECT artifact_id,artifact_type,created_bucket,publisher_pubkey,status,license
                FROM artifacts ORDER BY added_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    @synchronized
    def enqueue_publication(self, artifact_id: str) -> None:
        status = self.artifact_status(artifact_id)
        if status is None:
            raise KeyError(f"unknown artifact: {artifact_id}")
        if status == "revoked":
            raise ValueError(f"revoked artifact must not be published: {artifact_id}")
        with self.db:
            self.db.execute(
                """
                INSERT INTO publish_queue VALUES (?,?,?,NULL)
                ON CONFLICT(artifact_id) DO UPDATE SET status='queued', last_error=NULL
                """,
                (artifact_id, "queued", utc_now()),
            )

    @synchronized
    def queue_entries(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT artifact_id,status,queued_at,last_error FROM publish_queue ORDER BY queued_at"
        ).fetchall()
        return [dict(row) for row in rows]

    @synchronized
    def mark_queue(self, artifact_id: str, status: str, error: str | None = None) -> None:
        with self.db:
            self.db.execute(
                "UPDATE publish_queue SET status=?, last_error=? WHERE artifact_id=?",
                (status, error, artifact_id),
            )

    @synchronized
    def record_control_event(self, event: dict[str, Any], reward: float | None = None) -> int:
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO control_events(at,reward,event_json) VALUES (?,?,?)",
                (utc_now(), reward, canonical_json(event).decode("utf-8")),
            )
        return int(cursor.lastrowid)

    @synchronized
    def control_events(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM control_events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)
        ).fetchall()
        return [dict(row) for row in rows]

    @synchronized
    def audit(
        self,
        actor: str,
        action: str,
        payload: dict[str, Any] | None = None,
        artifact_id: str | None = None,
    ) -> str:
        payload_json = canonical_json(payload or {}).decode("utf-8")
        last = self.db.execute(
            "SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev_hash = last["entry_hash"] if last else "0" * 64
        at = utc_now()
        material = "\x1f".join([at, actor, action, artifact_id or "", payload_json, prev_hash])
        entry_hash = sha256_text(material)
        with self.db:
            self.db.execute(
                """
                INSERT INTO audit_log(at,actor,action,artifact_id,payload_json,prev_hash,entry_hash)
                VALUES (?,?,?,?,?,?,?)
                """,
                (at, actor, action, artifact_id, payload_json, prev_hash, entry_hash),
            )
        return entry_hash

    @synchronized
    def verify_audit_chain(self) -> dict[str, Any]:
        rows = self.db.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()
        prev_hash = "0" * 64
        for row in rows:
            material = "\x1f".join([
                row["at"], row["actor"], row["action"], row["artifact_id"] or "", row["payload_json"], prev_hash
            ])
            expected = sha256_text(material)
            if row["prev_hash"] != prev_hash or row["entry_hash"] != expected:
                return {"valid": False, "entry_count": len(rows), "broken_seq": row["seq"]}
            prev_hash = row["entry_hash"]
        return {"valid": True, "entry_count": len(rows), "broken_seq": None}

    @synchronized
    def audit_entries(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM audit_log ORDER BY seq DESC LIMIT ?", (max(1, min(limit, 500)),)
        ).fetchall()
        return [dict(row) for row in rows]
