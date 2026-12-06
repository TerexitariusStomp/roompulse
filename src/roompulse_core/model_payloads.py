"""SafeTensors model payload serialization helpers."""

from __future__ import annotations

import base64


def encode_safetensors_tensors(tensors: dict[str, list[float]]) -> str:
    try:
        import numpy as np
        from safetensors.numpy import save
    except ImportError as exc:
        raise RuntimeError("install roompulse-core[models] for SafeTensors payloads") from exc
    arrays = {name: np.array(values, dtype=np.float32) for name, values in tensors.items()}
    return base64.b64encode(save(arrays)).decode("ascii")


def decode_safetensors_tensors(encoded: str) -> dict[str, list[float]]:
    try:
        from safetensors.numpy import load
    except ImportError as exc:
        raise RuntimeError("install roompulse-core[models] for SafeTensors payloads") from exc
    arrays = load(base64.b64decode(encoded, validate=True))
    return {name: array.astype("float32").flatten().tolist() for name, array in arrays.items()}
