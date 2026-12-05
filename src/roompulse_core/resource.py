"""Local resource governor for operation beside live DJ software."""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class ResourceMode(StrEnum):
    NORMAL = "normal"
    DEGRADED = "degraded"
    CRITICAL = "critical"


class ResourceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    load_per_cpu: float = Field(ge=0)
    memory_used_ratio: float = Field(ge=0, le=1)
    cpu_count: int = Field(ge=1)


class ResourceDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ResourceMode
    perception_fps_scale: float = Field(gt=0, le=1)
    pause_seeding: bool
    defer_training: bool
    rationale: str


def read_mem_used_ratio(meminfo: Path = Path("/proc/meminfo")) -> float:
    values: dict[str, float] = {}
    try:
        for line in meminfo.read_text().splitlines():
            key, rest = line.split(":", 1)
            values[key] = float(rest.strip().split()[0])
        total = values["MemTotal"]
        available = values.get("MemAvailable", 0)
        return max(0.0, min(1.0, (total - available) / total))
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        return 0.5


def snapshot_resources(loadavg: Path = Path("/proc/loadavg")) -> ResourceSnapshot:
    cpus = os.cpu_count() or 1
    try:
        load1 = float(loadavg.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        load1 = float(cpus)
    return ResourceSnapshot(
        load_per_cpu=max(0.0, load1 / cpus),
        memory_used_ratio=read_mem_used_ratio(),
        cpu_count=cpus,
    )


class ResourceGovernor:
    def decide(self, snapshot: ResourceSnapshot) -> ResourceDecision:
        pressure = max(snapshot.load_per_cpu, snapshot.memory_used_ratio)
        if snapshot.load_per_cpu >= 0.9 or snapshot.memory_used_ratio >= 0.92:
            return ResourceDecision(
                mode=ResourceMode.CRITICAL,
                perception_fps_scale=0.25,
                pause_seeding=True,
                defer_training=True,
                rationale="host is near saturation; protect live audio/DJ operation first",
            )
        if pressure >= 0.7:
            return ResourceDecision(
                mode=ResourceMode.DEGRADED,
                perception_fps_scale=0.5,
                pause_seeding=True,
                defer_training=True,
                rationale="moderate host pressure; reduce perception and background federation work",
            )
        return ResourceDecision(
            mode=ResourceMode.NORMAL,
            perception_fps_scale=1.0,
            pause_seeding=False,
            defer_training=False,
            rationale="resource pressure is within normal budget",
        )
