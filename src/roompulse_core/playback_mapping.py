"""Explicit operator-configured playback command mappings."""

from __future__ import annotations

from pathlib import Path

from .io_utils import read_json_bounded
from .playback import ControlResult, VirtualDJNetworkControlAdapter
from .playback_semantics import (
    SemanticMappingSafety,
    semantic_slot,
    validate_command_text,
    validate_semantic_decision,
)
from .policy import PolicyDecision


class VirtualDJMappingConfig(SemanticMappingSafety):
    """Venue/DJ-approved semantic VDJscript mapping.

    Commands are explicit operator configuration, not reverse-engineered defaults. Execution is
    a dry run unless `dry_run` is explicitly set false after local validation.
    """

    intensify_command: str | None = None
    maintain_command: str | None = None
    reduce_command: str | None = None
    safety_hold_command: str | None = None
    require_explicit_commands: bool = True

    @classmethod
    def load(cls, path: str | Path) -> VirtualDJMappingConfig:
        return cls.model_validate(read_json_bounded(path))

    def command_for(self, decision: PolicyDecision) -> str | None:
        return {
            "safety_hold": self.safety_hold_command or self.reduce_command,
            "intensify": self.intensify_command,
            "maintain": self.maintain_command,
            "reduce": self.reduce_command,
        }[semantic_slot(decision)]


class MappedVirtualDJAdapter(VirtualDJNetworkControlAdapter):
    def __init__(self, mapping: VirtualDJMappingConfig, **kwargs):
        super().__init__(**kwargs)
        self.mapping = mapping
        self.capabilities = type(self.capabilities)(
            query=self.capabilities.query,
            execute=self.capabilities.execute,
            semantic_energy_control=True,
            library_control=self.capabilities.library_control,
        )

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        command = self.mapping.command_for(decision)
        if not command:
            return ControlResult(False, self.name, "no explicit operator-configured command for semantic intent", {"action": decision.action.value})
        errors = validate_semantic_decision(decision, self.mapping) + validate_command_text(command, self.mapping)
        payload = {"action": decision.action.value, "semantic_slot": semantic_slot(decision), "command": command}
        if errors:
            return ControlResult(False, self.name, "semantic playback mapping rejected intent: " + "; ".join(errors), payload)
        if self.mapping.dry_run:
            return ControlResult(False, self.name, "semantic command validated but dry_run is enabled", payload)
        try:
            response = self.execute(command)
        except OSError as exc:
            return ControlResult(False, self.name, f"VirtualDJ command not executed: {exc}", payload)
        payload["response"] = response
        return ControlResult(True, self.name, "explicit validated VDJscript command executed", payload)
