"""Bounded local file/JSON reading helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_MAX_INPUT_BYTES = 1_048_576


def read_bytes_bounded(path: str | Path, max_bytes: int = DEFAULT_MAX_INPUT_BYTES) -> bytes:
    target = Path(path)
    with target.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"input file exceeds {max_bytes} bytes: {target}")
    return data


def read_text_bounded(path: str | Path, max_bytes: int = DEFAULT_MAX_INPUT_BYTES) -> str:
    return read_bytes_bounded(path, max_bytes).decode("utf-8")


def read_json_bounded(path: str | Path, max_bytes: int = DEFAULT_MAX_INPUT_BYTES) -> Any:
    return json.loads(read_text_bounded(path, max_bytes))
