"""Explicit Art-Net lighting integration boundary."""

from __future__ import annotations

import socket
import struct
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .network_utils import validate_host_port
from .playback import ControlResult
from .policy import PolicyDecision

ARTNET_DMX_OPCODE = 0x5000
ARTNET_PROTOCOL_VERSION = 14


def clamp_dmx_channel(channel: int) -> int:
    if not 1 <= channel <= 512:
        raise ValueError("DMX channel must be in 1..512")
    return channel


def build_artnet_dmx_packet(
    universe: int,
    channels: dict[int, int],
    sequence: int = 0,
    physical: int = 0,
) -> bytes:
    """Build one Art-Net ArtDmx packet for an explicitly configured scene."""
    if not 0 <= universe <= 0x7FFF:
        raise ValueError("Art-Net universe must be in 0..32767")
    if not channels:
        raise ValueError("lighting scene must contain at least one DMX channel")
    values = {}
    for channel, value in channels.items():
        channel = clamp_dmx_channel(int(channel))
        if not 0 <= int(value) <= 255:
            raise ValueError("DMX values must be in 0..255")
        values[channel] = int(value)
    highest = max(values)
    length = highest + (highest % 2)
    data = bytearray(length)
    for channel, value in values.items():
        data[channel - 1] = value
    subuni = universe & 0xFF
    net = (universe >> 8) & 0x7F
    return (
        b"Art-Net\0"
        + struct.pack("<H", ARTNET_DMX_OPCODE)
        + struct.pack(">H", ARTNET_PROTOCOL_VERSION)
        + bytes([sequence & 0xFF, physical & 0xFF, subuni, net])
        + struct.pack(">H", length)
        + bytes(data)
    )


class LightingSceneMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    universe: int = Field(default=0, ge=0, le=32767)
    intensify_scene: dict[int, int] | None = None
    maintain_scene: dict[int, int] | None = None
    reduce_scene: dict[int, int] | None = None
    safety_hold_scene: dict[int, int] | None = None
    dry_run: bool = True
    max_scene_channels: int = Field(default=64, ge=1, le=512)

    def scene_for(self, direction: str) -> dict[int, int] | None:
        return {
            "intensify": self.intensify_scene,
            "maintain": self.maintain_scene,
            "reduce": self.reduce_scene,
            "safety_hold": self.safety_hold_scene or self.reduce_scene,
        }[direction]


class ArtNetLightingAdapter:
    """Send operator-configured lighting scenes over venue-local Art-Net."""

    name = "artnet-lighting"

    def __init__(self, host: str = "127.0.0.1", port: int = 6454, mapping: LightingSceneMapping | None = None) -> None:
        self.host, self.port = validate_host_port(host, port)
        self.mapping = mapping or LightingSceneMapping()
        self.sequence = 0

    def send_scene(self, scene: dict[int, int]) -> bytes:
        if len(scene) > self.mapping.max_scene_channels:
            raise ValueError("lighting scene exceeds configured channel budget")
        packet = build_artnet_dmx_packet(self.mapping.universe, scene, self.sequence)
        self.sequence = (self.sequence + 1) % 256
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(packet, (self.host, self.port))
        return packet

    def apply_policy_decision(self, decision: PolicyDecision) -> ControlResult:
        if decision.requires_human_confirmation or (
            decision.suppress_intensification and decision.intensity_delta > 0
        ):
            return ControlResult(False, self.name, "blocked by safety/human-confirmation gate", {"action": decision.action.value})
        if decision.intensity_delta > 0:
            direction = "intensify"
        elif decision.action.value == "safety-hold":
            direction = "safety_hold"
        elif decision.intensity_delta < 0:
            direction = "reduce"
        else:
            direction = "maintain"
        scene = self.mapping.scene_for(direction)
        payload: dict[str, Any] = {"direction": direction, "scene": scene or {}}
        if not scene:
            return ControlResult(False, self.name, "no explicit lighting scene configured", payload)
        if len(scene) > self.mapping.max_scene_channels:
            return ControlResult(False, self.name, "lighting scene exceeds configured channel budget", payload)
        if self.mapping.dry_run:
            return ControlResult(False, self.name, "lighting scene validated but dry_run is enabled", payload)
        try:
            packet = self.send_scene(scene)
        except (OSError, ValueError) as exc:
            return ControlResult(False, self.name, f"lighting scene not sent: {exc}", payload)
        payload["packet_bytes"] = len(packet)
        payload["lighting_energy"] = sum(scene.values()) / (255 * len(scene))
        return ControlResult(True, self.name, "explicit validated Art-Net scene sent", payload)
