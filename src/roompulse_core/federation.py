"""Artifact validation, quarantine, and publication orchestration."""

from __future__ import annotations

from dataclasses import dataclass

from .artifacts import MAX_ARTIFACT_BYTES, SignedArtifact
from .crypto import verify_content_signature
from .privacy import enforce_public_privacy
from .rollback import apply_revocation, revoked_target_id
from .store import NodeStore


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


def _authorized_revocation(
    revocation: SignedArtifact,
    target: SignedArtifact | None,
    trusted_revokers: set[str],
) -> bool:
    if target is None:
        return False
    publisher = revocation.content.publisher_pubkey
    return publisher == target.content.publisher_pubkey or publisher in trusted_revokers


def ingest_artifact_bytes(
    data: bytes,
    store: NodeStore,
    accepted_signers: set[str] | None = None,
    trusted_revokers: set[str] | None = None,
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
    revokers = trusted_revokers or set()
    revocation_applied = False
    revocation_ignored = False
    if artifact.content.artifact_type == "revocation":
        target_id = revoked_target_id(artifact)
        target = store.get_artifact(target_id) if target_id else None
        if _authorized_revocation(artifact, target, revokers):
            revocation_applied = apply_revocation(store, artifact)
        else:
            revocation_ignored = target is not None
    else:
        for revocation in store.artifacts_of_type("revocation"):
            if revoked_target_id(revocation) == artifact.artifact_id and _authorized_revocation(
                revocation, artifact, revokers
            ):
                revocation_applied = apply_revocation(store, revocation) or revocation_applied
    store.audit(
        "roompulse-federation",
        "artifact-ingested",
        {"status": status, "reason": reason, "revocation_applied": revocation_applied, "revocation_ignored": revocation_ignored},
        artifact.artifact_id,
    )
    return IngestResult(artifact.artifact_id, status, reason)


def publish_local_artifact(
    artifact: SignedArtifact,
    store: NodeStore,
    trusted_revokers: set[str] | None = None,
) -> IngestResult:
    validate_signed_artifact(artifact)
    if len(artifact.to_json_bytes()) > MAX_ARTIFACT_BYTES:
        raise ValueError("artifact exceeds 1 MiB prototype transport limit")
    for revocation in store.artifacts_of_type("revocation"):
        if revoked_target_id(revocation) == artifact.artifact_id and _authorized_revocation(
            revocation, artifact, trusted_revokers or set()
        ):
            raise ValueError("revoked artifact must not be republished")
    store.upsert_artifact(artifact, "validated")
    store.enqueue_publication(artifact.artifact_id)
    store.audit(
        "roompulse-federation",
        "artifact-publication-queued",
        {"strict_privacy_gate": "passed"},
        artifact.artifact_id,
    )
    return IngestResult(artifact.artifact_id, "queued", "validated and queued for publication")
