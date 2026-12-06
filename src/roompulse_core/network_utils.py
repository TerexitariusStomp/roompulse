"""Network endpoint and payload validation helpers."""

from __future__ import annotations

import math
import urllib.parse

MAX_NETWORK_RESPONSE_BYTES = 262_144
MAX_COMMAND_BYTES = 2_000


def validate_host_port(host: str, port: int) -> tuple[str, int]:
    if not host or len(host) > 253 or any(char.isspace() or ord(char) < 32 for char in host):
        raise ValueError("host must be a non-empty hostname or address without whitespace")
    if not 1 <= int(port) <= 65535:
        raise ValueError("port must be in 1..65535")
    return host, int(port)


def validate_http_endpoint(endpoint: str) -> str:
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("endpoint must be an http or https URL")
    if parsed.username or parsed.password:
        raise ValueError("endpoint must not embed credentials")
    if parsed.fragment:
        raise ValueError("endpoint must not contain a fragment")
    validate_host_port(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    return endpoint.rstrip("/")


def validate_timeout(timeout: float, minimum: float = 0.1, maximum: float = 30.0) -> float:
    value = float(timeout)
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"timeout must be finite and within {minimum}..{maximum} seconds")
    return value


def validate_network_command(command: str, max_length: int = MAX_COMMAND_BYTES) -> str:
    if not command or len(command) > max_length:
        raise ValueError(f"network command must be 1..{max_length} characters")
    if any(char in command for char in "\r\n\x00"):
        raise ValueError("network command must not contain CR, LF, or NUL")
    return command


def read_network_response_bounded(response, max_bytes: int = MAX_NETWORK_RESPONSE_BYTES) -> bytes:
    data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"network response exceeds {max_bytes} bytes")
    return data
