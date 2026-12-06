"""Publication privacy gate.

The gate is intentionally conservative. It is not proof of anonymity; it is a deterministic
first line of defense that blocks obvious raw-media, exact-identifier, precise-location,
precise-time, and executable-payload leakage before artifacts are signed or queued.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .artifacts import ArtifactContent


@dataclass(frozen=True)
class PrivacyViolation:
    path: str
    rule: str
    detail: str


class PrivacyGateError(ValueError):
    def __init__(self, violations: list[PrivacyViolation]):
        self.violations = violations
        msg = "; ".join(f"{v.path}: {v.rule}" for v in violations[:8])
        super().__init__(f"artifact failed privacy gate ({len(violations)} violations): {msg}")


FORBIDDEN_KEY_PARTS = {
    "face",
    "fingerprint",
    "biometric",
    "mac_address",
    "device_id",
    "deviceid",
    "ip_address",
    "ipaddress",
    "exact_timestamp",
    "raw_video",
    "raw_audio",
    "video_frame",
    "image_frame",
    "floor_plan",
    "customer_id",
    "pos_transaction",
    "payment_card",
    "email",
    "phone",
    "precise_location",
    "latitude",
    "longitude",
    "persistent_id",
    "private_key",
    "secret_key",
    "password",
    "token",
}

MEDIA_EXTENSION_RE = re.compile(
    r"\.(mp4|mov|mkv|avi|webm|jpg|jpeg|png|gif|wav|mp3|flac|ogg|m4a|aac)(\?|#|$)",
    re.IGNORECASE,
)
EXACT_TIME_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
EXECUTABLE_MIME_PARTS = ("application/x-executable", "application/x-dosexec", "application/x-sh")


def _walk(value: Any, path: str = "$"):
    stack = [(path, value)]
    while stack:
        current_path, item = stack.pop()
        yield current_path, item
        if isinstance(item, dict):
            for key, child in reversed(list(item.items())):
                child_path = f"{current_path}.{key}"
                if len(child_path) <= 2048:
                    stack.append((child_path, child))
        elif isinstance(item, (list, tuple)):
            for index, child in reversed(list(enumerate(item))):
                child_path = f"{current_path}[{index}]"
                if len(child_path) <= 2048:
                    stack.append((child_path, child))


def scan_value(value: Any) -> list[PrivacyViolation]:
    violations: list[PrivacyViolation] = []
    for path, item in _walk(value):
        if isinstance(item, dict):
            for key in item:
                normalized = key.lower().replace("-", "_")
                for forbidden in FORBIDDEN_KEY_PARTS:
                    if forbidden in normalized:
                        violations.append(
                            PrivacyViolation(f"{path}.{key}", "forbidden-key", forbidden)
                        )
        if isinstance(item, str):
            lowered = item.lower()
            if MEDIA_EXTENSION_RE.search(lowered):
                violations.append(PrivacyViolation(path, "raw-media-reference", item[:120]))
            if EXACT_TIME_RE.search(item):
                violations.append(PrivacyViolation(path, "exact-timestamp", item[:120]))
            if MAC_RE.search(item):
                violations.append(PrivacyViolation(path, "mac-address", item[:120]))
            if IP_RE.search(item):
                violations.append(PrivacyViolation(path, "ip-address", item[:120]))
            if any(part in lowered for part in EXECUTABLE_MIME_PARTS):
                violations.append(PrivacyViolation(path, "executable-payload-type", item[:120]))
            if len(item) > 4096 and not any(ch.isspace() for ch in item[:256]):
                violations.append(PrivacyViolation(path, "opaque-large-blob", f"{len(item)} chars"))
    return violations


def enforce_public_privacy(content: ArtifactContent) -> None:
    if content.privacy.classification != "public-anonymized":
        raise PrivacyGateError(
            [PrivacyViolation("$.privacy.classification", "not-public-anonymized", content.privacy.classification)]
        )
    violations = scan_value(content.unsigned_dict())
    if violations:
        raise PrivacyGateError(violations)
