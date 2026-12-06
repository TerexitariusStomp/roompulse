"""Signed rollback artifact helpers."""

from datetime import UTC, datetime

from .artifacts import ArtifactContent, ProvenanceMetadata, SignedArtifact
from .crypto import public_key_from_secret, sign_content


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
