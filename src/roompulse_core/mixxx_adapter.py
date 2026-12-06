"""Explicitly configured Mixxx OSC control adapter."""

from __future__ import annotations

import math
import socket
import struct
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator

from .io_utils import read_json_bounded
from .network_utils import validate_host_port
from .playback import ControlResult, PlaybackAdapter, PlaybackCapabilities
from .playback_semantics import SemanticMappingSafety, semantic_slot, validate_semantic_decision
from .policy import PolicyDecision


def validate_osc_address(address: str) -> str:
    if not address.startswith("/") or len(address) < 2:
        raise ValueError("OSC address must be a non-empty absolute path beginning with '/'")
    if address.endswith("/") or "//" in address:
        raise ValueError("OSC address segments must be non-empty")
    if any(ord(char) < 33 or ord(char) > 126 for char in address):
        raise ValueError("OSC address must use printable ASCII without whitespace")
    if any(char in address for char in "#*?,{}"):
        raise ValueError("explicit OSC control addresses must not contain pattern-matching characters")
    return address


def _osc_string(value: str) -> bytes:
    if "\x00" in value:
        raise ValueError("OSC strings must not contain NUL")
    try:
        raw = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("OSC strings must be ASCII") from exc
    size = (len(raw) + 1 + 3) // 4 * 4
    return raw + b"\0" * (size - len(raw))


def encode_osc_message(address: str, arguments: list[int | float | str] | None = None) -> bytes:
    """Encode one small OSC 1.0 message without importing a networking dependency."""
    validate_osc_address(address)
    tags = ""
    encoded_arguments = []
    for argument in arguments or []:
        if isinstance(argument, bool):
            raise TypeError("boolean OSC arguments are not supported by this adapter")
        if isinstance(argument, int):
            if not -(2**31) <= argument < 2**31:
                raise ValueError("integer OSC argument outside int32 range")
            tags += "i"
            encoded_arguments.append(struct.pack(">i", argument))
        elif isinstance(argument, float):
            if not math.isfinite(argument):
                raise ValueError("float OSC argument must be finite")
            tags += "f"
            encoded_arguments.append(struct.pack(">f", argument))
        elif isinstance(argument, str):
            tags += "s"
            encoded_arguments.append(_osc_string(argument))
        else:
            raise TypeError("OSC arguments must be int, float, or str")
    return _osc_string(address) + _osc_string("," + tags) + b"".join(encoded_arguments)


class MixxxOSCCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str
    value: int | float | str | None = None

    @field_validator("address")
    @classmethod
    def valid_address(cls, value: str) -> str:
        return validate_osc_address(value)


class MixxxCommandMapping(SemanticMappingSafety):
    intensify_command: str | MixxxOSCCommand | None = None
    maintain_command: str | MixxxOSCCommand | None = None
    reduce_command: str | MixxxOSCCommand | None = None
    safety_hold_command: str | MixxxOSCCommand | None = None

    def command_for(self, decision: PolicyDecision) -> str | MixxxOSCCommand | None:
        return {
            "safety_hold": self.safety_hold_command or self.reduce_command,
            "intensify": self.intensify_command,
            "maintain": self.maintain_command,
            "reduce": self.reduce_command,
        }[semantic_slot(decision)]

    @classmethod
    def load(cls, path: str | Path) -> MixxxCommandMapping:
        return cls.model_validate(read_json_bounded(path))


def normalize_mixxx_command(command: str | MixxxOSCCommand) -> MixxxOSCCommand:
    if isinstance(command, str):
        return MixxxOSCCommand(address=command)
    return command


class MixxxOSCAdapter(PlaybackAdapter):
    name = "mixxx-osc"
    capabilities = PlaybackCapabilities(query=False, execute=True, semantic_energy_control=False, library_control=False)

    def __init__(self, host: str = "127.0.0.1", port: int = 8000, mapping: MixxxCommandMapping | None = None):
        self.host, self.port = validate_host_port(host, port)
        self.mapping = mapping
        self.capabilities = PlaybackCapabilities(
            query=False,
            execute=True,
            semantic_energy_control=mapping is not None,
            library_control=False,
        )

    def send(self, command: str | MixxxOSCCommand) -> None:
        # Semantic validation belongs in the operator config; this validates only OSC wire format.
        normalized = normalize_mixxx_command(command)
        arguments = [] if normalized.value is None else [normalized.value]
        packet = encode_osc_message(normalized.address, arguments)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(packet, (self.host, self.port))

    def apply_intent(self, decision: PolicyDecision) -> ControlResult:
        command = self.mapping.command_for(decision) if self.mapping else None
        if not command:
            return ControlResult(False, self.name, "no explicit Mixxx OSC command configured", {"action": decision.action.value})
        errors = validate_semantic_decision(decision, self.mapping) if self.mapping else ["missing mapping"]
        try:
            normalized = normalize_mixxx_command(command)
            if self.mapping and self.mapping.command_allow_prefixes and not any(
                normalized.address.startswith(prefix) for prefix in self.mapping.command_allow_prefixes
            ):
                errors.append("OSC address is outside operator-configured allow prefixes")
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))
            normalized = None
        payload = {"action": decision.action.value, "semantic_slot": semantic_slot(decision)}
        if errors:
            return ControlResult(False, self.name, "semantic Mixxx mapping rejected intent: " + "; ".join(errors), payload)
        if self.mapping and self.mapping.dry_run:
            payload["command"] = normalized.model_dump(mode="json", exclude_none=True) if normalized else None
            return ControlResult(False, self.name, "semantic command validated but dry_run is enabled", payload)
        try:
            self.send(command)
        except (TypeError, ValueError) as exc:
            return ControlResult(False, self.name, f"invalid explicit Mixxx OSC command: {exc}", {"action": decision.action.value})
        except OSError as exc:
            return ControlResult(False, self.name, f"Mixxx OSC command not sent: {exc}", {"action": decision.action.value})
        return ControlResult(
            True,
            self.name,
            "explicit configured Mixxx OSC command sent",
            {"command": normalized.model_dump(mode="json", exclude_none=True), "sent_at": time.time()},
        )
