"""Shared validation for explicit semantic playback-control mappings."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

from .policy import PolicyAction, PolicyDecision

DEFAULT_DENY_COMMAND_RE = re.compile(r"(?i)\b(delete|erase|format|shutdown|reboot|exec|system|shell)\b")


class SemanticMappingSafety(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool = True
    max_abs_intensity_delta: int = Field(default=1, ge=1, le=2)
    require_known_transition_timing: bool = False
    allowed_transition_timings: list[str] = Field(default_factory=list)
    command_allow_prefixes: list[str] = Field(default_factory=list)
    command_deny_regex: str = DEFAULT_DENY_COMMAND_RE.pattern


def semantic_slot(decision: PolicyDecision) -> str:
    if decision.action == PolicyAction.SAFETY_HOLD:
        return "safety_hold"
    if decision.intensity_delta > 0:
        return "intensify"
    if decision.intensity_delta < 0:
        return "reduce"
    return "maintain"


def validate_semantic_decision(decision: PolicyDecision, safety: SemanticMappingSafety) -> list[str]:
    errors = []
    if decision.requires_human_confirmation:
        errors.append("decision requires human confirmation and must not be auto-executed")
    if decision.suppress_intensification and decision.intensity_delta > 0:
        errors.append("intensification is suppressed by policy")
    if abs(decision.intensity_delta) > safety.max_abs_intensity_delta:
        errors.append("intensity delta exceeds configured semantic mapping bound")
    if safety.require_known_transition_timing:
        allowed = set(safety.allowed_transition_timings)
        if not decision.transition_timing or decision.transition_timing not in allowed:
            errors.append("transition timing is not in the operator-approved semantic mapping")
    return errors


def validate_command_text(command: str, safety: SemanticMappingSafety, max_length: int = 500) -> list[str]:
    errors = []
    if not command or len(command) > max_length:
        errors.append("command must be non-empty and within the configured length budget")
    if any(ord(char) < 32 or ord(char) == 127 for char in command):
        errors.append("command must not contain control characters")
    if safety.command_allow_prefixes and not any(
        command.startswith(prefix) for prefix in safety.command_allow_prefixes
    ):
        errors.append("command is outside operator-configured allow prefixes")
    if safety.command_deny_regex and re.search(safety.command_deny_regex, command):
        errors.append("command matches the semantic mapping deny list")
    return errors
