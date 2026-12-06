"""Capability-aware playback adapter boundary."""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from .network_utils import (
    read_network_response_bounded,
    validate_http_endpoint,
    validate_network_command,
    validate_timeout,
)
from .policy import PolicyDecision


@dataclass(frozen=True)
class PlaybackCapabilities:
    query: bool = False
    execute: bool = False
    semantic_energy_control: bool = False
    library_control: bool = False


@dataclass(frozen=True)
class ControlResult:
    applied: bool
    adapter: str
    detail: str
    payload: dict[str, Any] = field(default_factory=dict)


class PlaybackAdapter(ABC):
    name: str
    capabilities: PlaybackCapabilities

    @abstractmethod
    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        """Apply a policy decision or explain why it cannot be represented."""


class SimulatedPlaybackAdapter(PlaybackAdapter):
    name = "simulated-playback"
    capabilities = PlaybackCapabilities(
        query=True, execute=True, semantic_energy_control=True, library_control=True
    )

    def __init__(self) -> None:
        self.intents: list[dict[str, Any]] = []

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        intent = decision.model_dump(mode="json")
        self.intents.append(intent)
        return ControlResult(
            applied=True,
            adapter=self.name,
            detail="intent recorded by simulated playback adapter",
            payload=intent,
        )


class VirtualDJNetworkControlAdapter(PlaybackAdapter):
    """Minimal official Network Control HTTP client.

    This adapter intentionally exposes low-level `/query` and `/execute` primitives only.
    Venue/DJ-specific VDJscript mappings must be configured and tested before any semantic
    energy-control capability is enabled. It does not reverse engineer or redistribute
    VirtualDJ functionality.
    """

    name = "virtualdj-network-control"
    capabilities = PlaybackCapabilities(
        query=True, execute=True, semantic_energy_control=False, library_control=False
    )

    def __init__(self, base_url: str = "http://127.0.0.1:8080", timeout: float = 1.5) -> None:
        self.base_url = validate_http_endpoint(base_url)
        self.timeout = validate_timeout(timeout, maximum=10.0)

    def _get(self, endpoint: str, command: str) -> str:
        encoded = urllib.parse.urlencode({"command": command})
        url = f"{self.base_url}/{endpoint}?{encoded}"
        with urllib.request.urlopen(url, timeout=self.timeout) as response:
            return read_network_response_bounded(response, 65536).decode("utf-8", errors="replace")

    def query(self, command: str) -> str:
        return self._get("query", validate_network_command(command))

    def execute(self, command: str) -> str:
        return self._get("execute", validate_network_command(command))

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        return ControlResult(
            applied=False,
            adapter=self.name,
            detail=(
                "semantic energy control is not enabled; configure and validate explicit "
                "VDJscript mappings before applying adaptive actions"
            ),
            payload={"requested_action": decision.action.value},
        )


class RateLimitedPlaybackAdapter(PlaybackAdapter):
    """Fail-closed cooldown wrapper for non-maintain semantic playback commands."""

    def __init__(
        self,
        adapter: PlaybackAdapter,
        cooldown_seconds: float = 30.0,
        limited_slots: set[str] | None = None,
    ) -> None:
        if not 0 < cooldown_seconds <= 3600:
            raise ValueError("playback cooldown must be within 0..3600 seconds")
        self.adapter = adapter
        self.cooldown_seconds = float(cooldown_seconds)
        self.limited_slots = limited_slots or {"intensify", "reduce", "safety_hold"}
        self.name = f"rate-limited-{adapter.name}"
        self.capabilities = adapter.capabilities
        self._last_applied: dict[str, float] = {}

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        from .playback_semantics import semantic_slot

        slot = semantic_slot(decision)
        now = time.monotonic()
        if slot in self.limited_slots:
            last = self._last_applied.get(slot)
            if last is not None and now - last < self.cooldown_seconds:
                return ControlResult(
                    False,
                    self.name,
                    f"playback command cooldown active for semantic slot {slot}",
                    {"action": decision.action.value, "semantic_slot": slot, "cooldown_seconds": self.cooldown_seconds},
                )
        result = self.adapter.apply_intent(decision)
        if result.applied:
            self._last_applied[slot] = now
            return ControlResult(result.applied, self.name, result.detail, result.payload)
        return ControlResult(result.applied, self.name, result.detail, result.payload)


class GuardedPlaybackOrchestrator:
    """Enforce human confirmation and safety policy before adapter execution."""

    def __init__(self, adapter: PlaybackAdapter):
        self.adapter = adapter

    def apply(self, decision: PolicyDecision) -> ControlResult:
        if decision.requires_human_confirmation or (
            decision.suppress_intensification and decision.intensity_delta > 0
        ):
            return ControlResult(
                applied=False,
                adapter=self.adapter.name,
                detail="blocked by safety/human-confirmation gate",
                payload={"action": decision.action.value},
            )
        try:
            return self.adapter.apply_intent(decision)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            return ControlResult(
                applied=False,
                adapter=self.adapter.name,
                detail=f"adapter failed closed without applying control: {type(exc).__name__}",
                payload={"action": decision.action.value},
            )


def control_result_json(result: ControlResult) -> str:
    return json.dumps(
        {
            "applied": result.applied,
            "adapter": result.adapter,
            "detail": result.detail,
            "payload": result.payload,
        },
        sort_keys=True,
    )
