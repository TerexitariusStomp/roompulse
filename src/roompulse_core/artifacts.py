"""Canonical signed artifact model for RoomPulse public knowledge exchange."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "roompulse.artifact.v1"
MAX_ARTIFACT_BYTES = 1_048_576
ARTIFACT_TYPES = Literal[
    "evidence_bundle",
    "model_update",
    "validation_attestation",
    "catalog_snapshot",
    "source_manifest",
    "revocation",
]


def canonical_json(value: Any) -> bytes:
    """Return deterministic JSON bytes used for artifact identity and signatures."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def digest_b64(value: Any) -> str:
    return base64.b64encode(hashlib.sha256(canonical_json(value)).digest()).decode("ascii")


def b64_sha256_bytes(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


class PrivacyMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classification: Literal["public-anonymized"] = "public-anonymized"
    transformations: list[str] = Field(default_factory=list)
    privacy_unit: str | None = None
    epsilon: float | None = Field(default=None, ge=0)


class ProvenanceMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_artifact_ids: list[str] = Field(default_factory=list)
    algorithm: str | None = None
    code_reference: str | None = None
    training_window: str | None = None
    validation_method: str | None = None


class ArtifactContent(BaseModel):
    """Unsigned artifact content.

    `created_bucket` is deliberately coarse. Exact event timestamps belong in private local
    storage, not publishable artifacts.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["roompulse.artifact.v1"] = SCHEMA_VERSION
    artifact_type: ARTIFACT_TYPES
    created_bucket: str
    publisher_pubkey: str
    license: str
    payload: dict[str, Any]
    provenance: ProvenanceMetadata = Field(default_factory=ProvenanceMetadata)
    privacy: PrivacyMetadata = Field(default_factory=PrivacyMetadata)

    @field_validator("created_bucket")
    @classmethod
    def coarse_bucket(cls, value: str) -> str:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{2})?", value):
            raise ValueError("created_bucket must be YYYY-MM-DD or YYYY-MM-DDTHH, never exact time")
        return value

    @field_validator("publisher_pubkey")
    @classmethod
    def valid_pubkey(cls, value: str) -> str:
        try:
            raw = base64.b64decode(value, validate=True)
        except Exception as exc:
            raise ValueError("publisher_pubkey must be base64") from exc
        if len(raw) != 32:
            raise ValueError("publisher_pubkey must decode to 32 bytes")
        return value

    def unsigned_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)

    def canonical_bytes(self) -> bytes:
        return canonical_json(self.unsigned_dict())

    def artifact_id(self) -> str:
        return digest_b64(self.unsigned_dict())


class ArtifactSignature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signer_pubkey: str
    signature: str
    signature_type: Literal["ed25519"] = "ed25519"


class SignedArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: ArtifactContent
    artifact_id: str
    signatures: list[ArtifactSignature] = Field(min_length=1)

    @classmethod
    def from_content(
        cls, content: ArtifactContent, signatures: list[ArtifactSignature]
    ) -> SignedArtifact:
        return cls(content=content, artifact_id=content.artifact_id(), signatures=signatures)

    def canonical_bytes(self) -> bytes:
        return canonical_json(self.content.unsigned_dict())

    def to_json_bytes(self) -> bytes:
        return canonical_json(self.model_dump(mode="json", exclude_none=True))

    @classmethod
    def from_json_bytes(cls, data: bytes) -> SignedArtifact:
        if len(data) > MAX_ARTIFACT_BYTES:
            raise ValueError("artifact exceeds 1 MiB transport limit")
        return cls.model_validate(json.loads(data.decode("utf-8")))
