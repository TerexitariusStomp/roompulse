"""Validation attestation and deterministic local replay helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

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


def replay_control_event_metrics(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute transparent aggregate metrics over locally recorded control events.

    This is descriptive validation evidence, not causal proof. Exact timestamps and local event
    payloads remain local; only aggregate counts/rates should be placed in attestations.
    """
    rewards = [float(row["reward"]) for row in events if row.get("reward") is not None]
    actions: dict[str, int] = {}
    for row in events:
        payload = row.get("event_json", row)
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        action = payload.get("decision", {}).get("action", "unknown") if isinstance(payload, dict) else "unknown"
        actions[action] = actions.get(action, 0) + 1
    return {
        "event_count": len(events),
        "reward_count": len(rewards),
        "mean_reward": sum(rewards) / len(rewards) if rewards else None,
        "positive_reward_rate": sum(1 for reward in rewards if reward > 0) / len(rewards) if rewards else None,
        "actions": dict(sorted(actions.items())),
        "validation_note": "local descriptive replay; not causal proof",
    }


def create_replay_validation_attestation(
    secret: str,
    target_artifact_id: str,
    events: list[dict[str, Any]],
    min_events: int = 3,
    min_mean_reward: float = 0.0,
) -> SignedArtifact:
    metrics = replay_control_event_metrics(events)
    if metrics["reward_count"] < min_events:
        result = "inconclusive"
    elif metrics["mean_reward"] is not None and metrics["mean_reward"] >= min_mean_reward:
        result = "pass"
    else:
        result = "fail"
    return create_validation_attestation(secret, target_artifact_id, result, metrics)
