"""Safety-first DJ-craft policy baseline."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from .room_state import EnvironmentalContext, RoomClassification, RoomState


class PolicyAction(StrEnum):
    SAFETY_HOLD = "safety-hold"
    OBSERVE_ONLY = "observe-only"
    MAINTAIN = "maintain"
    MAINTAIN_PEAK = "maintain-peak"
    INTENSIFY_AFTER_SECTION = "intensify-after-section"
    REDUCE_OR_CHANGE_CHANNEL = "reduce-or-change-channel"
    LOW_PRESSURE_DISCOVERY = "low-pressure-discovery"


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: PolicyAction
    intensity_delta: int = Field(ge=-2, le=2)
    suppress_intensification: bool
    requires_human_confirmation: bool
    transition_timing: str
    rationale: str
    confidence: float = Field(ge=0, le=1)


class RuleBasedDJPolicy:
    """Transparent fallback policy used before learned/bandit policies are trusted."""

    def decide(self, state: RoomState, context: EnvironmentalContext | None = None) -> PolicyDecision:
        context = context or EnvironmentalContext()
        section = context.track_section.lower()

        if state.classification == RoomClassification.SAFETY_CRITICAL or state.safety_risk >= 0.75:
            return PolicyDecision(
                action=PolicyAction.SAFETY_HOLD,
                intensity_delta=-1,
                suppress_intensification=True,
                requires_human_confirmation=True,
                transition_timing="operator-controlled",
                rationale="density/turbulence risk suppresses intensification regardless of engagement",
                confidence=state.confidence,
            )
        if state.classification == RoomClassification.UNCERTAIN or state.confidence < 0.35:
            return PolicyDecision(
                action=PolicyAction.OBSERVE_ONLY,
                intensity_delta=0,
                suppress_intensification=True,
                requires_human_confirmation=True,
                transition_timing="none",
                rationale="sensing confidence is too low for automation",
                confidence=state.confidence,
            )
        if state.classification == RoomClassification.HEAVING:
            return PolicyDecision(
                action=PolicyAction.MAINTAIN_PEAK,
                intensity_delta=0,
                suppress_intensification=False,
                requires_human_confirmation=False,
                transition_timing="next-section-boundary",
                rationale="high coordinated participation; avoid over-driving a successful floor",
                confidence=state.confidence,
            )
        if state.classification == RoomClassification.ENGAGED:
            if section in {"breakdown", "build", "buildup"}:
                return PolicyDecision(
                    action=PolicyAction.INTENSIFY_AFTER_SECTION,
                    intensity_delta=1,
                    suppress_intensification=False,
                    requires_human_confirmation=False,
                    transition_timing="post-drop-or-next-phrase",
                    rationale="engaged room and musical build support bounded intensification",
                    confidence=state.confidence,
                )
            return PolicyDecision(
                action=PolicyAction.MAINTAIN,
                intensity_delta=0,
                suppress_intensification=False,
                requires_human_confirmation=False,
                transition_timing="next-phrase",
                rationale="engagement is positive but not enough evidence for escalation",
                confidence=state.confidence,
            )
        if state.classification == RoomClassification.DRIFTING:
            return PolicyDecision(
                action=PolicyAction.REDUCE_OR_CHANGE_CHANNEL,
                intensity_delta=-1,
                suppress_intensification=True,
                requires_human_confirmation=True,
                transition_timing="next-section-boundary",
                rationale="negative migration plus weak engagement may reflect fatigue, heat, conversation preference, acoustics, or musical mismatch",
                confidence=state.confidence,
            )
        if state.classification == RoomClassification.SPARSE:
            return PolicyDecision(
                action=PolicyAction.LOW_PRESSURE_DISCOVERY,
                intensity_delta=0,
                suppress_intensification=False,
                requires_human_confirmation=False,
                transition_timing="next-phrase",
                rationale="sparse floor supports low-pressure exploration rather than forcing intensity",
                confidence=state.confidence,
            )
        return PolicyDecision(
            action=PolicyAction.MAINTAIN,
            intensity_delta=0,
            suppress_intensification=False,
            requires_human_confirmation=False,
            transition_timing="next-phrase",
            rationale="insufficient directional evidence; preserve DJ control",
            confidence=state.confidence,
        )
