"""Signed rollback artifact helpers and local revocation application."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from .artifacts import ArtifactContent, ProvenanceMetadata, SignedArtifact
from .crypto import public_key_from_secret, sign_content

if TYPE_CHECKING:
    from .store import NodeStore


def create_rollback(secret: str, target_artifact_id: str, replacement_artifact_id: str | None, reason: str) -> SignedArtifact:
    content = ArtifactContent(
        artifact_type="revocation",
        created_bucket=datetime.now(UTC).strftime("%Y-%m-%dT%H"),
        publisher_pubkey=public_key_from_secret(secret),
        license="AGPL-3.0-or-later",
        provenance=ProvenanceMetadata(source_artifact_ids=[target_artifact_id]),
        payload={"revoked_artifact_id": target_artifact_id, "replacement_artifact_id": replacement_artifact_id, "reason": reason[:500]},
    )
    return SignedArtifact.from_content(content, [sign_content(content, secret)])


def revoked_target_id(artifact: SignedArtifact) -> str | None:
    if artifact.content.artifact_type != "revocation":
        return None
    target = artifact.content.payload.get("revoked_artifact_id")
    return target if isinstance(target, str) and target else None


def apply_revocation(store: NodeStore, revocation: SignedArtifact) -> bool:
    """Mark the revocation target revoked in local catalog storage when present."""
    target_id = revoked_target_id(revocation)
    if not target_id:
        return False
    target = store.get_artifact(target_id)
    if target is None:
        return False
    store.upsert_artifact(target, "revoked")
    store.mark_queue(target_id, "revoked", "artifact revoked")
    store.audit(
        "roompulse-rollback",
        "artifact-revoked",
        {"revocation_artifact_id": revocation.artifact_id},
        target_id,
    )
    return True
