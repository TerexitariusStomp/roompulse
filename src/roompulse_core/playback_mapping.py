"""Explicit operator-configured playback command mappings."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .playback import ControlResult, VirtualDJNetworkControlAdapter
from .policy import PolicyDecision


class VirtualDJMappingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intensify_command: str | None = None
    maintain_command: str | None = None
    reduce_command: str | None = None
    require_explicit_commands: bool = True

    @classmethod
    def load(cls, path: str | Path) -> VirtualDJMappingConfig:
        return cls.model_validate(json.loads(Path(path).read_text()))


class MappedVirtualDJAdapter(VirtualDJNetworkControlAdapter):
    def __init__(self, mapping: VirtualDJMappingConfig, **kwargs):
        super().__init__(**kwargs)
        self.mapping = mapping

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        if decision.intensity_delta > 0:
            command = self.mapping.intensify_command
        elif decision.intensity_delta < 0:
            command = self.mapping.reduce_command
        else:
            command = self.mapping.maintain_command
        if not command:
            return ControlResult(False, self.name, "no explicit operator-configured command for intent", {"action": decision.action.value})
        response = self.execute(command)
        return ControlResult(True, self.name, "explicit configured VDJscript command executed", {"command": command, "response": response})
