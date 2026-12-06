"""Validation attestation helpers."""

from datetime import UTC, datetime

from .artifacts import ArtifactContent, ProvenanceMetadata, SignedArtifact
from .crypto import public_key_from_secret, sign_content


def create_validation_attestation(secret: str, target_artifact_id: str, result: str, metrics: dict | None = None) -> SignedArtifact:
    if result not in {"pass", "fail", "inconclusive"}:
        raise ValueError("result must be pass, fail, or inconclusive")
    content = ArtifactContent(
        artifact_type="validation_attestation",
        created_bucket=datetime.now(UTC).strftime("%Y-%m-%dT%H"),
        publisher_pubkey=public_key_from_secret(secret),
        license="AGPL-3.0-or-later",
        provenance=ProvenanceMetadata(source_artifact_ids=[target_artifact_id], validation_method="local-replay"),
        payload={"result": result, "metrics": metrics or {}},
    )
    return SignedArtifact.from_content(content, [sign_content(content, secret)])
