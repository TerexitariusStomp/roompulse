"""Threshold secret-sharing primitives for small federated numeric model updates.

This is a cryptographic building block, not a complete asynchronous secure-aggregation
protocol. Shares must be distributed only to their intended independent aggregators; publishing
all shares publicly would defeat confidentiality. Fixed-point encoding keeps canonical JSON
non-executable and deterministic enough for prototype artifact exchange.
"""

from __future__ import annotations

import math
import secrets
from datetime import UTC, datetime
from typing import Any

from .artifacts import ArtifactContent, ProvenanceMetadata, SignedArtifact
from .crypto import public_key_from_secret, sign_content

PRIME = 2**127 - 1
FIXED_POINT_SCALE = 1_000_000
MAX_SHARE_VALUE = 10**9


class SecureAggregationError(ValueError):
    pass


def _validate_parameters(parameters: dict[str, list[float]]) -> dict[str, list[float]]:
    if not parameters:
        raise SecureAggregationError("parameters must be non-empty")
    result: dict[str, list[float]] = {}
    for name, values in parameters.items():
        if not isinstance(name, str) or not isinstance(values, list) or not values:
            raise SecureAggregationError("parameter names must be strings and values non-empty lists")
        numeric = [float(value) for value in values]
        if any(not math.isfinite(value) or abs(value) > MAX_SHARE_VALUE for value in numeric):
            raise SecureAggregationError("parameters must be finite and within fixed-point range")
        result[name] = numeric
    return result


def _eval_polynomial(coefficients: list[int], x: int) -> int:
    value = 0
    power = 1
    for coefficient in coefficients:
        value = (value + coefficient * power) % PRIME
        power = (power * x) % PRIME
    return value


def split_numeric_parameters(
    parameters: dict[str, list[float]], threshold: int, share_count: int
) -> dict[str, Any]:
    """Split numeric vectors into threshold Shamir shares over a prime field."""
    parameters = _validate_parameters(parameters)
    if not 2 <= threshold <= share_count <= 255:
        raise SecureAggregationError("threshold must be at least 2 and no greater than share_count <= 255")
    shares = [
        {"x": index, "parameters": {name: [0] * len(values) for name, values in parameters.items()}}
        for index in range(1, share_count + 1)
    ]
    for name, values in parameters.items():
        for value_index, value in enumerate(values):
            integer = round(value * FIXED_POINT_SCALE)
            coefficients = [integer % PRIME] + [secrets.randbelow(PRIME) for _ in range(threshold - 1)]
            for share in shares:
                share["parameters"][name][value_index] = str(_eval_polynomial(coefficients, share["x"]))
    return {
        "scheme": "roompulse.shamir-fixedpoint.v1",
        "prime": str(PRIME),
        "fixed_point_scale": FIXED_POINT_SCALE,
        "threshold": threshold,
        "share_count": share_count,
        "shares": shares,
    }


def _decode_signed(integer: int) -> int:
    return integer - PRIME if integer > PRIME // 2 else integer


def combine_secure_shares(shares: list[dict[str, Any]], threshold: int) -> dict[str, list[float]]:
    """Recombine at least `threshold` unique shares into numeric vectors."""
    unique: dict[int, dict[str, Any]] = {}
    for share in shares:
        try:
            x = int(share["x"])
            parameters = share["parameters"]
        except (KeyError, TypeError, ValueError) as exc:
            raise SecureAggregationError("malformed secure share") from exc
        if not 1 <= x <= 255 or x in unique:
            raise SecureAggregationError("share x coordinates must be unique integers in 1..255")
        unique[x] = parameters
    if len(unique) < threshold:
        raise SecureAggregationError("insufficient unique shares for threshold reconstruction")
    selected = list(unique.items())[:threshold]
    shapes = {
        name: len(values)
        for name, values in selected[0][1].items()
    }
    if not shapes:
        raise SecureAggregationError("secure shares contain no parameters")
    for _, parameters in selected:
        if {name: len(values) for name, values in parameters.items()} != shapes:
            raise SecureAggregationError("secure share parameter shapes do not match")

    result: dict[str, list[float]] = {}
    for name, length in shapes.items():
        result[name] = []
        for index in range(length):
            total = 0
            for i, (x_i, parameters_i) in enumerate(selected):
                numerator = 1
                denominator = 1
                for j, (x_j, _) in enumerate(selected):
                    if i == j:
                        continue
                    numerator = (numerator * (-x_j)) % PRIME
                    denominator = (denominator * (x_i - x_j)) % PRIME
                raw_share_value = parameters_i[name][index]
                if isinstance(raw_share_value, str):
                    if len(raw_share_value) > 40 or not raw_share_value.isdigit():
                        raise SecureAggregationError("share values must be canonical field-element integers")
                    share_value = int(raw_share_value)
                elif isinstance(raw_share_value, int) and not isinstance(raw_share_value, bool):
                    share_value = raw_share_value
                else:
                    raise SecureAggregationError("share values must be canonical field-element integers")
                if not 0 <= share_value < PRIME:
                    raise SecureAggregationError("share values must be within the prime field")
                lagrange = numerator * pow(denominator, -1, PRIME) % PRIME
                total = (total + share_value * lagrange) % PRIME
            result[name].append(_decode_signed(total) / FIXED_POINT_SCALE)
    return result


def create_secure_model_share_artifacts(
    secret: str,
    parameters: dict[str, list[float]],
    threshold: int,
    share_count: int,
) -> list[SignedArtifact]:
    """Create signed model-update artifacts carrying individual threshold shares.

    These artifacts are intended for independent aggregation parties, not for publishing every
    share to one public location. The caller remains responsible for secure share transport.
    """
    material = split_numeric_parameters(parameters, threshold, share_count)
    artifacts = []
    for share in material["shares"]:
        content = ArtifactContent(
            artifact_type="model_update",
            created_bucket=datetime.now(UTC).strftime("%Y-%m-%dT%H"),
            publisher_pubkey=public_key_from_secret(secret),
            license="AGPL-3.0-or-later",
            provenance=ProvenanceMetadata(algorithm="shamir-fixedpoint-secure-share"),
            payload={
                "secure_aggregation_scheme": material["scheme"],
                "threshold": threshold,
                "share_count": share_count,
                "share": share,
            },
        )
        artifacts.append(SignedArtifact.from_content(content, [sign_content(content, secret)]))
    return artifacts


def combine_secure_model_share_artifacts(artifacts: list[SignedArtifact]) -> dict[str, Any]:
    """Combine compatible signed secure-share artifacts into plaintext numeric parameters."""
    shares = []
    thresholds = set()
    skipped = 0
    for artifact in artifacts:
        payload = artifact.content.payload
        if (
            artifact.content.artifact_type != "model_update"
            or payload.get("secure_aggregation_scheme") != "roompulse.shamir-fixedpoint.v1"
            or not isinstance(payload.get("share"), dict)
        ):
            skipped += 1
            continue
        thresholds.add(int(payload.get("threshold", 0)))
        shares.append(payload["share"])
    if len(thresholds) != 1:
        raise SecureAggregationError("secure share artifacts do not share exactly one threshold")
    threshold = thresholds.pop()
    return {
        "aggregation": "threshold-secret-shared-reconstruction",
        "threshold": threshold,
        "input_shares": len(shares),
        "skipped_artifacts": skipped,
        "parameters": combine_secure_shares(shares, threshold),
        "confidentiality_note": "secure only when shares are held by independent aggregators and fewer than threshold collude",
    }


def split_then_combine_roundtrip(
    parameters: dict[str, list[float]], threshold: int, share_count: int
) -> dict[str, list[float]]:
    """Convenience helper used by local tests and dry-run validation."""
    material = split_numeric_parameters(parameters, threshold, share_count)
    return combine_secure_shares(material["shares"], threshold)
