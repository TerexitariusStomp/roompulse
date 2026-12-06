"""Privacy-preserving ONVIF, Frigate, and ModelPipe analytics adapters.

These adapters are input-boundary normalizers. They may receive venue-local detector events,
but they emit only aggregate zone metrics and never propagate track IDs, snapshots, clips,
faces, or detector-specific identifiers into the control plane.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import secrets
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .inputs import InputCapability, InputDescriptor, ZoneMetricsSource
from .io_utils import read_text_bounded
from .network_utils import (
    read_network_response_bounded,
    validate_http_endpoint,
    validate_timeout,
)
from .perception import RectZone
from .room_state import ZoneMetrics, ZoneRole

FORBIDDEN_ANALYTICS_KEYS = {
    "face",
    "face_embedding",
    "embedding",
    "snapshot",
    "clip",
    "image",
    "frame",
    "mac_address",
    "device_id",
    "person_id",
}


def reject_identity_or_media_fields(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in FORBIDDEN_ANALYTICS_KEYS:
                raise ValueError(f"identity/media-bearing analytics field is forbidden: {key}")
            reject_identity_or_media_fields(child)
    elif isinstance(value, list):
        for child in value:
            reject_identity_or_media_fields(child)


class FrigateEventAggregator(ZoneMetricsSource):
    """Aggregate venue-local Frigate person events into privacy-safe zone-window metrics."""

    def __init__(
        self,
        zone_roles: dict[str, ZoneRole] | None = None,
        window_seconds: float = 30.0,
        max_window_events: int = 200,
        max_tracks: int = 1000,
    ) -> None:
        self.zone_roles = zone_roles or {}
        self.window_seconds = window_seconds
        self.events: deque[dict[str, Any]] = deque(maxlen=max_window_events)
        self.tracks: dict[str, dict[str, Any]] = {}
        self.max_tracks = max(1, int(max_tracks))
        self.descriptor = InputDescriptor(
            input_id="frigate-event-aggregator",
            capability=InputCapability.CAMERA_NATIVE_ANALYTICS,
            zones=sorted(self.zone_roles),
        )

    def process_event(self, event: dict[str, Any], at: float | None = None) -> None:
        reject_identity_or_media_fields(event)
        at = time.time() if at is None else float(at)
        item = event.get("after", event)
        if not isinstance(item, dict) or item.get("label") != "person":
            return
        zones = item.get("current_zones") or item.get("entered_zones") or []
        if isinstance(zones, str):
            zones = [zones]
        confidence = max(0.0, min(1.0, float(item.get("score", item.get("top_score", 0.5)) or 0.5)))
        entered = set(item.get("entered_zones") or [])
        event_type = str(event.get("type", "update"))
        track_key = str(item.get("id", item.get("track_id", "anonymous")))
        if len(track_key) > 128 or len(zones) > 64 or not math.isfinite(confidence):
            return
        zone_set = {str(zone) for zone in zones if len(str(zone)) <= 120}
        if event_type == "end":
            self.tracks.pop(track_key, None)
        elif zone_set:
            if track_key not in self.tracks and len(self.tracks) >= self.max_tracks:
                oldest = min(self.tracks, key=lambda key: self.tracks[key]["at"])
                self.tracks.pop(oldest, None)
            self.tracks[track_key] = {"zones": zone_set, "at": at, "confidence": confidence}
        for zone in zone_set:
            self.events.append(
                {
                    "zone": zone,
                    "at": at,
                    "confidence": confidence,
                    "entered": zone in entered,
                    "ended": event_type == "end",
                }
            )

    def read_zone_metrics(self, at: float | None = None) -> list[ZoneMetrics]:
        at = time.time() if at is None else float(at)
        cutoff = at - self.window_seconds
        active = [event for event in self.events if event["at"] >= cutoff]
        self.tracks = {
            key: track for key, track in self.tracks.items() if at - track["at"] <= self.window_seconds
        }
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for event in active:
            grouped[event["zone"]].append(event)
        zones = set(grouped) | {zone for track in self.tracks.values() for zone in track["zones"]}
        metrics = []
        for zone in sorted(zones):
            rows = grouped.get(zone, [])
            active_count = sum(1 for track in self.tracks.values() if zone in track["zones"])
            confidence = (
                sum(row["confidence"] for row in rows) / len(rows)
                if rows else sum(track["confidence"] for track in self.tracks.values() if zone in track["zones"]) / max(1, active_count)
            )
            metrics.append(
                ZoneMetrics(
                    zone_id=zone,
                    role=self.zone_roles.get(zone, ZoneRole.DANCEFLOOR if "floor" in zone else ZoneRole.OTHER),
                    occupancy=max(0, active_count),
                    active_ratio=min(1.0, active_count / 8),
                    motion_energy=min(1.0, len(rows) / 12),
                    beat_alignment=0.0,
                    phase_coherence=0.0,
                    density=0.0,
                    turbulence=0.0,
                    entries=sum(1 for row in rows if row["entered"]),
                    exits=sum(1 for row in rows if row["ended"]),
                    camera_confidence=min(0.7, confidence),
                )
            )
        return metrics


def _bbox_center(bbox: list[float], frame_width: float | None = None, frame_height: float | None = None) -> tuple[float, float]:
    if len(bbox) != 4:
        raise ValueError("bbox must contain x, y, width, height")
    x, y, width, height = (float(value) for value in bbox)
    if frame_width and max(x, x + width) > 1:
        x, width = x / frame_width, width / frame_width
    if frame_height and max(y, y + height) > 1:
        y, height = y / frame_height, height / frame_height
    return x + width / 2, y + height / 2


def normalize_modelpipe_frame(
    frame: dict[str, Any], zones: list[RectZone], max_occupancy_per_zone: int = 80
) -> list[ZoneMetrics]:
    """Normalize one ModelPipe analytics JSON frame into zone occupancy/activity metrics."""
    reject_identity_or_media_fields(frame)
    detections = frame.get("detections", [])
    if not isinstance(detections, list):
        raise TypeError("ModelPipe analytics frame must contain a detections list")
    grouped: dict[str, list[dict[str, Any]]] = {zone.zone_id: [] for zone in zones}
    for detection in detections:
        if not isinstance(detection, dict) or detection.get("label") not in {"person", "people"}:
            continue
        cx, cy = _bbox_center(detection.get("bbox", []), frame.get("width"), frame.get("height"))
        for zone in zones:
            if zone.x <= cx <= zone.x + zone.width and zone.y <= cy <= zone.y + zone.height:
                grouped[zone.zone_id].append(detection)
                break
    metrics = []
    for zone in zones:
        rows = grouped[zone.zone_id]
        occupancy = min(max_occupancy_per_zone, len(rows))
        confidence = (
            sum(float(row.get("confidence", row.get("score", 0.6))) for row in rows) / len(rows)
            if rows else 0.35
        )
        metrics.append(
            ZoneMetrics(
                zone_id=zone.zone_id,
                role=zone.role,
                occupancy=occupancy,
                active_ratio=min(1.0, occupancy / max(1, max_occupancy_per_zone // 3)),
                motion_energy=float(frame.get("motion_energy", 0.0)),
                beat_alignment=0.0,
                phase_coherence=0.0,
                density=min(1.0, occupancy / max(1, max_occupancy_per_zone)),
                turbulence=0.0,
                camera_confidence=max(0.25, min(0.85, confidence)),
            )
        )
    return metrics


class ModelPipeJSONLSource(ZoneMetricsSource):
    """Read newline-delimited ModelPipe analytics JSON and return the latest frame."""

    def __init__(self, path: str | Path, zones: list[RectZone]) -> None:
        self.path = Path(path)
        self.zones = zones
        self.descriptor = InputDescriptor(
            input_id=str(self.path), capability=InputCapability.CAMERA_NATIVE_ANALYTICS, zones=[z.zone_id for z in zones]
        )

    def read_zone_metrics(self) -> list[ZoneMetrics]:
        lines = [line for line in read_text_bounded(self.path).splitlines() if line.strip()]
        if not lines:
            return []
        frame = json.loads(lines[-1])
        return normalize_modelpipe_frame(frame, self.zones)


def _simple_items(element: ET.Element) -> dict[str, str]:
    items: dict[str, str] = {}
    for item in element.iter():
        if not item.tag.endswith("SimpleItem"):
            continue
        name = item.attrib.get("Name") or item.attrib.get("name")
        value = item.attrib.get("Value") or item.attrib.get("value")
        if name and value is not None:
            items[name] = value
    return items


def parse_onvif_event_xml(
    xml_text: str,
    zone_by_source: dict[str, str] | None = None,
    zone_roles: dict[str, ZoneRole] | None = None,
) -> list[ZoneMetrics]:
    """Parse ONVIF analytics/event XML into aggregate zone metrics.

    Supports common SimpleItem spellings for people/object count and motion. Unknown analytics
    are ignored rather than propagated.
    """
    zone_by_source = zone_by_source or {}
    zone_roles = zone_roles or {}
    root = ET.fromstring(xml_text)
    messages = [
        element for element in root.iter()
        if element.tag.rsplit("}", 1)[-1] == "Message"
    ]
    by_zone: dict[str, dict[str, float]] = defaultdict(lambda: {"count": 0.0, "motion": 0.0, "confidence": 0.5})
    for message in messages:
        items = _simple_items(message)
        source = items.get("VideoSourceToken") or items.get("Source") or items.get("source") or "unknown"
        zone = zone_by_source.get(source, source)
        count_text = items.get("PeopleCount") or items.get("ObjectCount") or items.get("Count") or "0"
        motion_text = items.get("Motion") or items.get("IsMotion") or items.get("MotionDetected") or "false"
        try:
            count = float(count_text)
        except ValueError:
            count = 0.0
        motion = 1.0 if motion_text.lower() in {"true", "1", "yes"} else 0.0
        by_zone[zone]["count"] += max(0.0, count)
        by_zone[zone]["motion"] = max(by_zone[zone]["motion"], motion)
    return [
        ZoneMetrics(
            zone_id=zone,
            role=zone_roles.get(zone, ZoneRole.DANCEFLOOR if "floor" in zone else ZoneRole.OTHER),
            occupancy=int(values["count"]),
            active_ratio=min(1.0, values["count"] / 10),
            motion_energy=values["motion"],
            beat_alignment=0.0,
            phase_coherence=0.0,
            density=0.0,
            turbulence=0.0,
            camera_confidence=0.55,
        )
        for zone, values in sorted(by_zone.items())
    ]


class ONVIFPullPointClient:
    """Minimal ONVIF PullPoint SOAP client for venue-local analytics events."""

    def __init__(self, endpoint: str, username: str | None = None, password: str | None = None, timeout: float = 3.0) -> None:
        self.endpoint = validate_http_endpoint(endpoint)
        self.username = username
        self.password = password
        self.timeout = validate_timeout(timeout, maximum=10.0)

    def _security_header(self) -> str:
        if self.username is None or self.password is None:
            return ""
        nonce = base64.b64encode(secrets.token_bytes(16))
        created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        digest = base64.b64encode(
            hashlib.sha1(base64.b64decode(nonce) + created.encode() + self.password.encode()).digest()
        ).decode()
        return (
            f'<wsse:Security xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd">'
            f'<wsse:UsernameToken><wsse:Username>{xml_escape(self.username)}</wsse:Username>'
            f'<wsse:Password Type="PasswordDigest">{digest}</wsse:Password>'
            f'<wsse:Nonce>{nonce.decode()}</wsse:Nonce><wsu:Created xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">{created}</wsu:Created>'
            f'</wsse:UsernameToken></wsse:Security>'
        )

    def pull_messages(self, timeout_seconds: int = 1, message_limit: int = 10) -> str:
        if not 1 <= int(timeout_seconds) <= 30 or not 1 <= int(message_limit) <= 100:
            raise ValueError("ONVIF pull timeout must be 1..30s and message limit 1..100")
        envelope = (
            '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
            'xmlns:tev="http://www.onvif.org/ver10/events/wsdl">'
            f'<s:Header>{self._security_header()}</s:Header><s:Body>'
            f'<tev:PullMessages><tev:Timeout>PT{int(timeout_seconds)}S</tev:Timeout>'
            f'<tev:MessageLimit>{int(message_limit)}</tev:MessageLimit></tev:PullMessages>'
            '</s:Body></s:Envelope>'
        )
        request = urllib.request.Request(
            self.endpoint,
            data=envelope.encode(),
            headers={"Content-Type": "application/soap+xml; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return read_network_response_bounded(response).decode("utf-8", errors="replace")
