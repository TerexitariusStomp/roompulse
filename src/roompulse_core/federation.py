"""Artifact validation, quarantine, and publication orchestration."""

from __future__ import annotations

from dataclasses import dataclass

from .artifacts import SignedArtifact
from .crypto import verify_content_signature
from .privacy import enforce_public_privacy
from .rollback import apply_revocation
from .store import NodeStore

MAX_ARTIFACT_BYTES = 1_048_576


@dataclass(frozen=True)
class IngestResult:
    artifact_id: str
    status: str
    reason: str


def validate_signed_artifact(artifact: SignedArtifact) -> None:
    if artifact.artifact_id != artifact.content.artifact_id():
        raise ValueError("artifact_id does not match canonical content")
    enforce_public_privacy(artifact.content)
    if not any(
        verify_content_signature(artifact.content, signature) for signature in artifact.signatures
    ):
        raise ValueError("no valid publisher signature")


def ingest_artifact_bytes(
    data: bytes,
    store: NodeStore,
    accepted_signers: set[str] | None = None,
) -> IngestResult:
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ValueError("artifact exceeds 1 MiB prototype transport limit")
    artifact = SignedArtifact.from_json_bytes(data)
    validate_signed_artifact(artifact)
    accepted = accepted_signers or set()
    trusted = artifact.content.publisher_pubkey in accepted
    status = "validated" if trusted else "quarantined"
    reason = "trusted signer" if trusted else "valid artifact from untrusted signer; quarantined"
    store.upsert_artifact(artifact, status)
    if artifact.content.artifact_type == "revocation":
        apply_revocation(store, artifact)
    store.audit(
        "roompulse-federation",
        "artifact-ingested",
        {"status": status, "reason": reason},
        artifact.artifact_id,
    )
    return IngestResult(artifact.artifact_id, status, reason)


def publish_local_artifact(
    artifact: SignedArtifact,
    store: NodeStore,
) -> IngestResult:
    validate_signed_artifact(artifact)
    if len(artifact.to_json_bytes()) > MAX_ARTIFACT_BYTES:
        raise ValueError("artifact exceeds 1 MiB prototype transport limit")
    store.upsert_artifact(artifact, "validated")
    store.enqueue_publication(artifact.artifact_id)
    store.audit(
        "roompulse-federation",
        "artifact-publication-queued",
        {"strict_privacy_gate": "passed"},
        artifact.artifact_id,
    )
    return IngestResult(artifact.artifact_id, "queued", "validated and queued for publication")
