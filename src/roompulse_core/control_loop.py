"""Minimal local control-loop composition for simulation and future live adapters."""

from __future__ import annotations

from typing import Any

from .playback import ControlResult, GuardedPlaybackOrchestrator
from .policy import RuleBasedDJPolicy
from .resource import ResourceGovernor, ResourceMode, snapshot_resources
from .room_state import EnvironmentalContext, ZoneMetrics, estimate_room_state

EMERGENCY_STOP_KEY = "emergency_stop"


def run_control_step(
    zones: list[ZoneMetrics],
    context: EnvironmentalContext,
    orchestrator: GuardedPlaybackOrchestrator,
    policy: RuleBasedDJPolicy | None = None,
    lighting_adapter=None,
    check_resources: bool = True,
    safety_interlock=None,
) -> dict[str, Any]:
    policy = policy or RuleBasedDJPolicy()
    state = estimate_room_state(zones, context)
    decision = policy.decide(state, context)
    resource_snapshot = snapshot_resources() if check_resources else None
    resource_decision = ResourceGovernor().decide(resource_snapshot) if resource_snapshot else None
    emergency_stopped = bool(safety_interlock and safety_interlock())

    if emergency_stopped:
        result = ControlResult(
            applied=False,
            adapter=orchestrator.adapter.name,
            detail="blocked because emergency stop is engaged",
            payload={"emergency_stop": True},
        )
    elif resource_decision and resource_decision.mode == ResourceMode.CRITICAL:
        result = ControlResult(
            applied=False,
            adapter=orchestrator.adapter.name,
            detail="blocked because host resource mode is critical",
            payload={"resource_mode": resource_decision.mode.value},
        )
    else:
        result = orchestrator.apply(decision)

    lighting_result = None
    if lighting_adapter is not None:
        if emergency_stopped:
            lighting_result = ControlResult(
                applied=False,
                adapter=getattr(lighting_adapter, "name", "lighting"),
                detail="blocked because emergency stop is engaged",
                payload={"emergency_stop": True},
            )
        elif resource_decision and resource_decision.mode == ResourceMode.CRITICAL:
            lighting_result = ControlResult(
                applied=False,
                adapter=getattr(lighting_adapter, "name", "lighting"),
                detail="blocked because host resource mode is critical",
                payload={"resource_mode": resource_decision.mode.value},
            )
        else:
            try:
                lighting_result = lighting_adapter.apply_policy_decision(decision)
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                lighting_result = ControlResult(
                    applied=False,
                    adapter=getattr(lighting_adapter, "name", "lighting"),
                    detail=f"lighting adapter failed closed: {type(exc).__name__}",
                    payload={"action": decision.action.value},
                )

    return {
        "room_state": state.model_dump(mode="json"),
        "decision": decision.model_dump(mode="json"),
        "emergency_stop": emergency_stopped,
        "resource": resource_decision.model_dump(mode="json") if resource_decision else None,
        "lighting_result": None if lighting_result is None else {
            "applied": lighting_result.applied,
            "adapter": lighting_result.adapter,
            "detail": lighting_result.detail,
            "payload": lighting_result.payload,
        },
        "playback_result": {
            "applied": result.applied,
            "adapter": result.adapter,
            "detail": result.detail,
            "payload": result.payload,
        },
    }
