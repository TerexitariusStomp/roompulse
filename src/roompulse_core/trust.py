"""Explicit trust/adoption policy for federated artifacts."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import SignedArtifact


class TrustPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted_publishers: set[str] = Field(default_factory=set)
    accepted_validators: set[str] = Field(default_factory=set)
    validator_quorum: int = Field(default=1, ge=1)
    max_artifact_age_hours: int | None = Field(default=None, ge=1)


class TrustDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adopt: bool
    quarantine: bool
    reason: str
    publisher_trusted: bool
    validator_count: int


def evaluate_model_artifact(
    artifact: SignedArtifact,
    validation_attestations: list[SignedArtifact],
    policy: TrustPolicy,
) -> TrustDecision:
    publisher_trusted = artifact.content.publisher_pubkey in policy.accepted_publishers
    target = artifact.artifact_id
    validators = {
        item.content.publisher_pubkey
        for item in validation_attestations
        if item.content.artifact_type == "validation_attestation"
        and target in item.content.provenance.source_artifact_ids
        and item.content.publisher_pubkey in policy.accepted_validators
        and item.content.payload.get("result") == "pass"
    }
    enough_validation = len(validators) >= policy.validator_quorum
    adopt = publisher_trusted and enough_validation
    return TrustDecision(
        adopt=adopt,
        quarantine=not adopt,
        reason=(
            "trusted publisher and validator quorum reached"
            if adopt
            else "missing trusted publisher or validator quorum"
        ),
        publisher_trusted=publisher_trusted,
        validator_count=len(validators),
    )
