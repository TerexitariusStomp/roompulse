"""MQTT zone-metrics source using the venue-local event bus pattern."""

from __future__ import annotations

import json
import threading

from .inputs import InputCapability, InputDescriptor, ZoneMetricsSource, normalize_zone_metrics
from .network_utils import validate_host_port, validate_timeout
from .room_state import ZoneMetrics


class MQTTZoneMetricsSource(ZoneMetricsSource):
    def __init__(self, host: str, topic: str, port: int = 1883, timeout: float = 2.0) -> None:
        self.host, self.port = validate_host_port(host, port)
        if not topic or len(topic) > 200 or "\x00" in topic:
            raise ValueError("MQTT topic must be non-empty and bounded")
        self.topic = topic
        self.timeout = validate_timeout(timeout, maximum=10.0)
        self.latest: list[ZoneMetrics] = []
        self.descriptor = InputDescriptor(
            input_id=f"mqtt://{host}:{port}/{topic}",
            capability=InputCapability.CAMERA_NATIVE_ANALYTICS,
            zones=[],
        )

    def read_zone_metrics(self) -> list[ZoneMetrics]:
        try:
            import paho.mqtt.client as mqtt
        except ImportError as exc:
            raise RuntimeError("install roompulse-core[mqtt] for MQTT ingestion") from exc
        done = threading.Event()
        error: list[Exception] = []

        def on_message(client, userdata, message):
            _ = client, userdata
            try:
                if len(message.payload) > 65536:
                    raise ValueError("MQTT metrics payload exceeds 65536 bytes")
                raw = json.loads(message.payload.decode("utf-8"))
                items = raw.get("zones", raw if isinstance(raw, list) else [])
                self.latest = [normalize_zone_metrics(item) for item in items]
            except Exception as exc:  # noqa: BLE001 - propagate after client shutdown
                error.append(exc)
            finally:
                done.set()

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_message = on_message
        client.connect(self.host, self.port, keepalive=5)
        client.subscribe(self.topic)
        client.loop_start()
        done.wait(self.timeout)
        client.loop_stop()
        client.disconnect()
        if error:
            raise ValueError(f"invalid MQTT zone metrics: {error[0]}") from error[0]
        if not done.is_set():
            raise TimeoutError(f"no MQTT zone metrics received on {self.topic}")
        return self.latest
