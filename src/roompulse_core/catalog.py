"""Signed catalog snapshot construction for replicated artifact discovery."""

from __future__ import annotations

from datetime import UTC, datetime

from .artifacts import ArtifactContent, SignedArtifact
from .crypto import public_key_from_secret, sign_content
from .store import NodeStore


def catalog_snapshot_payload(store: NodeStore, limit: int = 500) -> dict:
    rows = store.search("", limit)
    return {
        "schema": "roompulse.catalog-snapshot.v1",
        "artifact_count": len(rows),
        "entries": [
            {
                "artifact_id": row["artifact_id"],
                "artifact_type": row["artifact_type"],
                "created_bucket": row["created_bucket"],
                "publisher_pubkey": row["publisher_pubkey"],
                "license": row["license"],
            }
            for row in rows
        ],
    }


def create_catalog_snapshot(store: NodeStore, secret_key_b64: str, limit: int = 500) -> SignedArtifact:
    content = ArtifactContent(
        artifact_type="catalog_snapshot",
        created_bucket=datetime.now(UTC).strftime("%Y-%m-%dT%H"),
        publisher_pubkey=public_key_from_secret(secret_key_b64),
        license="AGPL-3.0-or-later",
        payload=catalog_snapshot_payload(store, limit),
    )
    return SignedArtifact.from_content(content, [sign_content(content, secret_key_b64)])
