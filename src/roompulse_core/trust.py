"""Explicit trust/adoption policy for federated artifacts."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import SignedArtifact
from .crypto import verify_content_signature
from .rollback import revoked_target_id


class TrustPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted_publishers: set[str] = Field(default_factory=set)
    accepted_validators: set[str] = Field(default_factory=set)
    trusted_revokers: set[str] = Field(default_factory=set)
    validator_quorum: int = Field(default=1, ge=1)
    max_artifact_age_hours: int | None = Field(default=None, ge=1)


class TrustDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adopt: bool
    quarantine: bool
    reason: str
    publisher_trusted: bool
    validator_count: int


def _valid_signature(artifact: SignedArtifact) -> bool:
    return any(verify_content_signature(artifact.content, signature) for signature in artifact.signatures)


def _created_at(content_bucket: str) -> datetime:
    fmt = "%Y-%m-%dT%H" if "T" in content_bucket else "%Y-%m-%d"
    return datetime.strptime(content_bucket, fmt).replace(tzinfo=UTC)


def _age_failure(artifact: SignedArtifact, policy: TrustPolicy, now: datetime) -> str | None:
    created = _created_at(artifact.content.created_bucket)
    age_hours = (now - created).total_seconds() / 3600
    if age_hours < -1:
        return "artifact created bucket is too far in the future"
    if policy.max_artifact_age_hours is not None and age_hours > policy.max_artifact_age_hours:
        return "artifact exceeds maximum trusted age"
    return None


def _trusted_revocation(
    artifact: SignedArtifact,
    revocations: list[SignedArtifact],
    policy: TrustPolicy,
) -> SignedArtifact | None:
    authorities = policy.trusted_revokers | {artifact.content.publisher_pubkey}
    for revocation in revocations:
        if (
            revocation.content.artifact_type == "revocation"
            and revoked_target_id(revocation) == artifact.artifact_id
            and revocation.content.publisher_pubkey in authorities
            and _valid_signature(revocation)
        ):
            return revocation
    return None


def evaluate_model_artifact(
    artifact: SignedArtifact,
    validation_attestations: list[SignedArtifact],
    policy: TrustPolicy,
    revocations: list[SignedArtifact] | None = None,
    now: datetime | None = None,
) -> TrustDecision:
    now = now or datetime.now(UTC)
    publisher_trusted = artifact.content.publisher_pubkey in policy.accepted_publishers
    target = artifact.artifact_id
    validators = {
        item.content.publisher_pubkey
        for item in validation_attestations
        if item.content.artifact_type == "validation_attestation"
        and target in item.content.provenance.source_artifact_ids
        and item.content.publisher_pubkey in policy.accepted_validators
        and item.content.payload.get("result") == "pass"
        and _valid_signature(item)
    }
    enough_validation = len(validators) >= policy.validator_quorum

    reason = None
    if not _valid_signature(artifact):
        reason = "artifact has no valid publisher signature"
    elif _trusted_revocation(artifact, revocations or [], policy):
        reason = "artifact revoked by a trusted authority"
    else:
        reason = _age_failure(artifact, policy, now)
    if reason is None and not (publisher_trusted and enough_validation):
        reason = "missing trusted publisher or validator quorum"

    adopt = reason is None
    return TrustDecision(
        adopt=adopt,
        quarantine=not adopt,
        reason=reason or "trusted publisher and validator quorum reached",
        publisher_trusted=publisher_trusted,
        validator_count=len(validators),
    )


def select_adopted_model_artifacts(
    artifacts: list[SignedArtifact],
    validation_attestations: list[SignedArtifact],
    revocations: list[SignedArtifact],
    policy: TrustPolicy,
) -> tuple[list[SignedArtifact], list[tuple[str, TrustDecision]]]:
    """Return adopted model artifacts and explicit rejection decisions for the rest."""
    adopted: list[SignedArtifact] = []
    rejected: list[tuple[str, TrustDecision]] = []
    for artifact in artifacts:
        if artifact.content.artifact_type != "model_update":
            continue
        decision = evaluate_model_artifact(artifact, validation_attestations, policy, revocations)
        if decision.adopt:
            adopted.append(artifact)
        else:
            rejected.append((artifact.artifact_id, decision))
    return adopted, rejected
