"""Explicitly configured Mixxx OSC control adapter."""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .playback import ControlResult, PlaybackAdapter, PlaybackCapabilities
from .policy import PolicyDecision


class MixxxCommandMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intensify_command: str | None = None
    maintain_command: str | None = None
    reduce_command: str | None = None

    @classmethod
    def load(cls, path: str | Path) -> MixxxCommandMapping:
        return cls.model_validate(json.loads(Path(path).read_text()))


class MixxxOSCAdapter(PlaybackAdapter):
    name = "mixxx-osc"
    capabilities = PlaybackCapabilities(query=False, execute=True, semantic_energy_control=False, library_control=False)

    def __init__(self, host: str = "127.0.0.1", port: int = 8000, mapping: MixxxCommandMapping | None = None):
        self.host = host
        self.port = port
        self.mapping = mapping

    def send(self, command: str) -> None:
        # Mixxx OSC convention is /[deck]/[command]; validation belongs in the operator config.
        path = command if command.startswith("/") else f"/{command}"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(path.encode(), (self.host, self.port))

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        command = {
            1: self.mapping.intensify_command if self.mapping else None,
            -1: self.mapping.reduce_command if self.mapping else None,
            0: self.mapping.maintain_command if self.mapping else None,
        }[decision.intensity_delta]
        if not command:
            return ControlResult(False, self.name, "no explicit Mixxx OSC command configured", {"action": decision.action.value})
        self.send(command)
        return ControlResult(True, self.name, "explicit configured Mixxx OSC command sent", {"command": command, "sent_at": time.time()})
