"""Section-aware causal experiment validation for control-policy evidence."""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import SignedArtifact
from .validation import create_validation_attestation


class ExperimentObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_key: str = Field(min_length=1, max_length=120)
    arm: Literal["control", "treatment"]
    period: Literal["baseline", "followup"]
    track_section: str = "unknown"
    engagement_score: float = Field(ge=0, le=1)
    confidence: float = Field(default=1, ge=0, le=1)


def assign_experiment_arm(unit_key: str, experiment_id: str, treatment_ratio: float = 0.5) -> str:
    """Deterministically assign a local unit to control/treatment without central coordination."""
    if not 0 < treatment_ratio < 1:
        raise ValueError("treatment_ratio must be between zero and one")
    digest = hashlib.sha256(f"{experiment_id}\x1f{unit_key}".encode()).digest()
    draw = int.from_bytes(digest[:8], "big") / 2**64
    return "treatment" if draw < treatment_ratio else "control"


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _variance(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    return sum((value - mean) ** 2 for value in values) / (len(values) - 1)


def difference_in_differences(observations: list[ExperimentObservation], min_units_per_arm: int = 2) -> dict[str, Any]:
    """Estimate a transparent difference-in-differences effect over local aggregate units.

    The result is evidence for validation, not proof of causality. Units are local aggregate
    section/time windows and must never be person identifiers.
    """
    grouped: dict[tuple[str, str], dict[str, list[ExperimentObservation]]] = defaultdict(lambda: defaultdict(list))
    for observation in observations:
        grouped[(observation.unit_key, observation.arm)][observation.period].append(observation)

    rows = []
    for (unit, arm), periods in grouped.items():
        if "baseline" not in periods or "followup" not in periods:
            continue
        baseline = _mean([row.engagement_score for row in periods["baseline"]])
        followup = _mean([row.engagement_score for row in periods["followup"]])
        confidence = min(
            _mean([row.confidence for row in periods["baseline"]]),
            _mean([row.confidence for row in periods["followup"]]),
        )
        section = periods["followup"][0].track_section
        rows.append({"unit": unit, "arm": arm, "delta": followup - baseline, "confidence": confidence, "section": section})

    treatment = [row["delta"] for row in rows if row["arm"] == "treatment"]
    control = [row["delta"] for row in rows if row["arm"] == "control"]
    effect = _mean(treatment) - _mean(control) if treatment and control else 0.0
    variance = (_variance(treatment) / len(treatment) if treatment else 0) + (
        _variance(control) / len(control) if control else 0
    )
    standard_error = math.sqrt(variance)
    ci_half = 1.96 * standard_error
    sections: dict[str, dict[str, int]] = defaultdict(lambda: {"control": 0, "treatment": 0})
    for row in rows:
        sections[row["section"]][row["arm"]] += 1
    max_balance_gap = 0.0
    for counts in sections.values():
        total = counts["control"] + counts["treatment"]
        if total:
            max_balance_gap = max(max_balance_gap, abs(counts["treatment"] - counts["control"]) / total)
    sufficient = len(treatment) >= min_units_per_arm and len(control) >= min_units_per_arm
    return {
        "method": "difference-in-differences",
        "treatment_units": len(treatment),
        "control_units": len(control),
        "effect": effect,
        "standard_error": standard_error if math.isfinite(standard_error) else None,
        "ci95_low": effect - ci_half if math.isfinite(ci_half) else None,
        "ci95_high": effect + ci_half if math.isfinite(ci_half) else None,
        "treatment_mean_delta": _mean(treatment) if treatment else None,
        "control_mean_delta": _mean(control) if control else None,
        "mean_confidence": _mean([row["confidence"] for row in rows]) if rows else 0.0,
        "section_counts": dict(sorted(sections.items())),
        "max_section_balance_gap": max_balance_gap,
        "sufficient_sample": sufficient,
        "causal_note": "section-aware aggregate DiD evidence; not proof of causality",
    }


def evaluate_experiment(
    observations: list[ExperimentObservation],
    min_units_per_arm: int = 2,
    min_effect: float = 0.0,
    max_section_balance_gap: float = 0.6,
) -> dict[str, Any]:
    metrics = difference_in_differences(observations, min_units_per_arm)
    if not metrics["sufficient_sample"]:
        result = "inconclusive"
    elif metrics["max_section_balance_gap"] > max_section_balance_gap:
        result = "inconclusive"
        metrics["design_warning"] = "treatment/control section balance is weak"
    elif metrics["ci95_low"] is not None and metrics["ci95_low"] >= min_effect:
        result = "pass"
    elif metrics["ci95_high"] is not None and metrics["ci95_high"] < min_effect:
        result = "fail"
    else:
        result = "inconclusive"
    metrics["result"] = result
    return metrics


def create_experiment_validation_attestation(
    secret: str,
    target_artifact_id: str,
    observations: list[ExperimentObservation],
    min_units_per_arm: int = 2,
) -> SignedArtifact:
    metrics = evaluate_experiment(observations, min_units_per_arm)
    return create_validation_attestation(secret, target_artifact_id, metrics.pop("result"), metrics)
