"""Aggregate-only sound, environmental, lighting-feedback, and POS integrations."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .io_utils import read_json_bounded
from .room_state import EnvironmentalContext

COARSE_BUCKET_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2})?$")
FORBIDDEN_INTEGRATION_KEYS = {
    "customer_id",
    "transaction_id",
    "payment_card",
    "card_number",
    "device_id",
    "mac_address",
    "employee_id",
    "microphone_id",
    "raw_audio",
    "waveform",
    "precise_location",
    "latitude",
    "longitude",
}


def reject_forbidden_integration_keys(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in FORBIDDEN_INTEGRATION_KEYS:
                raise ValueError(f"integration field is forbidden: {key}")
            reject_forbidden_integration_keys(child)
    elif isinstance(value, list):
        for child in value:
            reject_forbidden_integration_keys(child)


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def normalize_sound_level(raw: dict[str, Any], spl_floor: float = 55.0, spl_ceiling: float = 110.0) -> dict[str, float]:
    """Normalize aggregate sound pressure/level telemetry without accepting audio content."""
    reject_forbidden_integration_keys(raw)
    if "loudness" in raw:
        loudness = clamp01(float(raw["loudness"]))
        spl = float(raw.get("spl_db", spl_floor + loudness * (spl_ceiling - spl_floor)))
    elif "spl_db" in raw:
        spl = float(raw["spl_db"])
        loudness = clamp01((spl - spl_floor) / (spl_ceiling - spl_floor))
    elif "dbfs" in raw:
        dbfs = max(-80.0, min(0.0, float(raw["dbfs"])))
        spl = float(raw.get("equivalent_spl_db", 0.0)) or None
        loudness = clamp01((dbfs + 60.0) / 60.0)
        return {"loudness": loudness, **({"sound_pressure_db": spl} if spl is not None else {})}
    else:
        raise ValueError("sound integration requires loudness, spl_db, or dbfs")
    if not 0 <= spl <= 140:
        raise ValueError("spl_db outside plausible 0..140 range")
    return {"loudness": loudness, "sound_pressure_db": spl}


def normalize_environmental_sensor(raw: dict[str, Any]) -> dict[str, float]:
    """Normalize aggregate environmental sensor telemetry."""
    reject_forbidden_integration_keys(raw)
    result: dict[str, float] = {}
    if "temperature_c" in raw:
        temperature = float(raw["temperature_c"])
        if not -20 <= temperature <= 60:
            raise ValueError("temperature_c outside plausible range")
        result["temperature_c"] = temperature
    if "humidity_ratio" in raw:
        result["humidity_ratio"] = clamp01(float(raw["humidity_ratio"]))
    elif "humidity_percent" in raw:
        result["humidity_ratio"] = clamp01(float(raw["humidity_percent"]) / 100)
    if "co2_ppm" in raw:
        co2 = float(raw["co2_ppm"])
        if not 300 <= co2 <= 10000:
            raise ValueError("co2_ppm outside plausible range")
        result["co2_ppm"] = co2
    if "lighting_energy" in raw:
        result["lighting_energy"] = clamp01(float(raw["lighting_energy"]))
    if not result:
        raise ValueError("environmental integration contains no recognized aggregate metrics")
    return result


def normalize_pos_aggregate(raw: dict[str, Any]) -> dict[str, float | str]:
    """Normalize aggregate POS/bar-demand data; customer and transaction data are forbidden."""
    reject_forbidden_integration_keys(raw)
    bucket = raw.get("bucket")
    if bucket is not None and not COARSE_BUCKET_RE.fullmatch(str(bucket)):
        raise ValueError("POS aggregate bucket must be YYYY-MM-DD or YYYY-MM-DDTHH")
    orders = max(0, int(raw.get("orders_count", raw.get("order_count", 0))))
    items = max(0, int(raw.get("items_count", 0)))
    queue = max(0, int(raw.get("bar_queue_length", raw.get("queue_length", 0))))
    capacity = max(1, int(raw.get("service_capacity", 8)))
    sales_rate = max(0.0, float(raw.get("sales_rate", orders / 30 if orders else 0.0)))
    queue_pressure = clamp01(queue / capacity)
    demand_pressure = clamp01(sales_rate / 12)
    return {
        **({"bucket": str(bucket)} if bucket else {}),
        "orders_count": float(orders),
        "items_count": float(items),
        "pos_order_rate": sales_rate,
        "bar_pressure": clamp01(0.7 * queue_pressure + 0.3 * demand_pressure),
    }


def build_environmental_context(
    base: EnvironmentalContext | None = None,
    sound: dict[str, Any] | None = None,
    environmental: dict[str, Any] | None = None,
    pos: dict[str, Any] | None = None,
) -> EnvironmentalContext:
    """Fuse aggregate integration outputs into the existing environmental context model."""
    values = base.model_dump(mode="json") if base else {}
    if sound:
        values.update(normalize_sound_level(sound))
    if environmental:
        values.update(normalize_environmental_sensor(environmental))
    if pos:
        pos_values = normalize_pos_aggregate(pos)
        values["bar_pressure"] = pos_values["bar_pressure"]
        values["pos_order_rate"] = pos_values["pos_order_rate"]
    return EnvironmentalContext.model_validate(values)


class AggregateJSONIntegrationSource:
    """Small file-backed source used for local tests, calibration, and venue adapters."""

    def __init__(self, path: str | Path, normalizer) -> None:
        self.path = Path(path)
        self.normalizer = normalizer

    def read(self) -> dict[str, Any]:
        return self.normalizer(read_json_bounded(self.path))
