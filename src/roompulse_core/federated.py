"""Small robust aggregation primitives for artifact-mediated federated learning.

The first networked models should be small interpretable policy/reward priors. JSON numeric
vectors are supported for small interpretable models; `parameters_safetensors` is supported
for non-executable binary tensor exchange when the optional models extra is installed.
"""

from __future__ import annotations

import math
import statistics
from typing import Any

from .artifacts import SignedArtifact

MAX_PARAMETERS = 100_000


class ModelUpdateError(ValueError):
    pass


def extract_numeric_parameters(payload: dict[str, Any]) -> dict[str, list[float]]:
    parameters = payload.get("parameters")
    encoded = payload.get("parameters_safetensors")
    if parameters is not None and encoded is not None:
        raise ModelUpdateError("model update must not contain ambiguous JSON and SafeTensors parameters")
    if parameters is None and encoded is not None:
        if not isinstance(encoded, str) or len(encoded) > 1_500_000:
            raise ModelUpdateError("SafeTensors parameter payload is missing or too large")
        try:
            from .model_payloads import decode_safetensors_tensors

            parameters = decode_safetensors_tensors(encoded)
        except (RuntimeError, ValueError, TypeError) as exc:
            raise ModelUpdateError(f"invalid SafeTensors parameter payload: {exc}") from exc
    if not isinstance(parameters, dict) or not parameters:
        raise ModelUpdateError("model update payload must contain non-empty numeric parameters")
    count = 0
    result: dict[str, list[float]] = {}
    for name, values in parameters.items():
        if not isinstance(name, str) or not isinstance(values, list) or not values:
            raise ModelUpdateError("parameter names must be strings and values non-empty lists")
        if len(values) > 10_000:
            raise ModelUpdateError(f"parameter {name!r} is too large")
        try:
            numeric = [float(value) for value in values]
        except (TypeError, ValueError) as exc:
            raise ModelUpdateError(f"parameter {name!r} contains non-numeric values") from exc
        if any(not math.isfinite(value) for value in numeric):
            raise ModelUpdateError(f"parameter {name!r} contains non-finite values")
        result[name] = numeric
        count += len(numeric)
    if count > MAX_PARAMETERS:
        raise ModelUpdateError("model update exceeds prototype parameter budget")
    return result


def coordinatewise_median(updates: list[dict[str, list[float]]]) -> dict[str, list[float]]:
    if not updates:
        raise ModelUpdateError("no model updates supplied")
    shape = {name: len(values) for name, values in updates[0].items()}
    compatible = []
    for update in updates:
        if {name: len(values) for name, values in update.items()} == shape:
            compatible.append(update)
    if not compatible:
        raise ModelUpdateError("no shape-compatible model updates")
    aggregated: dict[str, list[float]] = {}
    for name, length in shape.items():
        aggregated[name] = [
            statistics.median(update[name][index] for update in compatible)
            for index in range(length)
        ]
    return aggregated


def aggregate_model_artifacts(artifacts: list[SignedArtifact]) -> dict[str, Any]:
    updates = []
    skipped = 0
    for artifact in artifacts:
        if artifact.content.artifact_type != "model_update":
            skipped += 1
            continue
        try:
            updates.append(extract_numeric_parameters(artifact.content.payload))
        except ModelUpdateError:
            skipped += 1
    parameters = coordinatewise_median(updates)
    return {
        "aggregation": "coordinatewise-median",
        "input_updates": len(updates),
        "skipped_artifacts": skipped,
        "parameters": parameters,
        "robustness_note": "median limits single-party coordinate influence but is not a complete Sybil/poisoning defense",
    }
