"""Delayed reward computation and local control-event history."""

from __future__ import annotations

from typing import Any

from .policy import PolicyDecision
from .room_state import RoomState


def clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def compute_delayed_reward(before: RoomState, after: RoomState, decision: PolicyDecision) -> float:
    """Compute a transparent prototype reward over a delayed response window.

    This is not causal proof. It is a local learning signal that must later be evaluated with
    section-aware counterfactuals, covariates, and human validation.
    """
    engagement_delta = after.engagement_score - before.engagement_score
    participation_delta = after.participation_ratio - before.participation_ratio
    migration_delta = after.migration_balance - before.migration_balance
    safety_delta = before.safety_risk - after.safety_risk
    confidence = min(before.confidence, after.confidence)

    reward = (
        0.48 * engagement_delta
        + 0.22 * participation_delta
        + 0.15 * migration_delta
        + 0.25 * safety_delta
    )
    if decision.suppress_intensification and after.safety_risk > before.safety_risk:
        reward -= 0.2
    return clamp(reward * confidence)


def control_event_payload(result: dict[str, Any], reward: float | None = None) -> dict[str, Any]:
    return {
        "room_state": result.get("room_state", {}),
        "decision": result.get("decision", {}),
        "playback_result": result.get("playback_result", {}),
        "lighting_result": result.get("lighting_result"),
        "emergency_stop": bool(result.get("emergency_stop", False)),
        "resource": result.get("resource"),
        "reward": reward,
    }
