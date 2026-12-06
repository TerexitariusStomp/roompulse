"""Bounded local file/JSON reading helpers."""

from __future__ import annotations

import json
import os
import tempfile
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



def write_text_private_atomic(path: str | Path, content: str) -> Path:
    """Write private local state atomically with owner-only permissions."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, target)
        os.chmod(target, 0o600)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return target
