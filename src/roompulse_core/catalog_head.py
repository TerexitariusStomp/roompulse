"""BEP44 mutable catalog-head boundary for strict-serverless discovery.

Catalog heads are tiny signed public metadata pointers. They must not contain raw artifacts,
precise timestamps, peer identity data, or private venue state.
"""

from __future__ import annotations

import base64
import hashlib
import time
from typing import Any

from nacl.signing import SigningKey

from .artifacts import canonical_json
from .privacy import scan_value
from .torrenting import LibtorrentBackend

DEFAULT_CATALOG_SALT = "roompulse-catalog-v1"
MAX_BEP44_VALUE_BYTES = 1000


class CatalogHeadError(ValueError):
    pass


def ed25519_bep44_key_bytes(secret_key_b64: str) -> tuple[bytes, bytes]:
    """Return `(private64, public32)` in the form libtorrent's BEP44 helper expects."""
    seed = base64.b64decode(secret_key_b64, validate=True)
    key = SigningKey(seed)
    return bytes(key) + bytes(key.verify_key), bytes(key.verify_key)


def catalog_head_target_id(public_key_b64: str, salt: str = DEFAULT_CATALOG_SALT) -> str:
    public_key = base64.b64decode(public_key_b64, validate=True)
    return hashlib.sha1(public_key + salt.encode()).hexdigest()


def validate_catalog_head_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("schema") != "roompulse.catalog-head.v1":
        raise CatalogHeadError("unsupported catalog head schema")
    artifact_id = payload.get("catalog_artifact_id")
    if not isinstance(artifact_id, str) or not 32 <= len(artifact_id) <= 128:
        raise CatalogHeadError("catalog artifact id is missing or invalid")
    infohash = payload.get("catalog_torrent_infohash")
    if infohash is not None and (
        not isinstance(infohash, str)
        or len(infohash) not in {40, 64}
        or any(char not in "0123456789abcdefABCDEF" for char in infohash)
    ):
        raise CatalogHeadError("catalog torrent infohash must be hex sha1/sha256 text")
    sequence = payload.get("sequence_hint")
    if sequence is not None and (not isinstance(sequence, int) or sequence < 0 or sequence > 2**63 - 1):
        raise CatalogHeadError("catalog sequence hint is outside the valid range")
    try:
        if len(base64.b64decode(artifact_id, validate=True)) != 32:
            raise ValueError("invalid digest length")
    except Exception as exc:
        raise CatalogHeadError("catalog artifact id must be a base64 sha256 digest") from exc
    encoded = canonical_json(payload)
    if len(encoded) > MAX_BEP44_VALUE_BYTES:
        raise CatalogHeadError("catalog head exceeds BEP44 small-value budget")
    violations = scan_value(payload)
    if violations:
        raise CatalogHeadError(f"catalog head failed privacy scan: {violations[0].rule}")
    return payload


def build_catalog_head_payload(
    catalog_artifact_id: str,
    catalog_torrent_infohash: str | None = None,
    sequence_hint: int | None = None,
    peer_hints: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": "roompulse.catalog-head.v1",
        "catalog_artifact_id": catalog_artifact_id,
    }
    if catalog_torrent_infohash:
        payload["catalog_torrent_infohash"] = catalog_torrent_infohash
    if sequence_hint is not None:
        payload["sequence_hint"] = int(sequence_hint)
    if peer_hints:
        payload["peer_hints"] = peer_hints[:8]
    return validate_catalog_head_payload(payload)


def _wire_bytes(value) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode()
    return bytes(value)


class DHTCatalogHeadClient:
    """Publish/read mutable catalog heads through libtorrent's BEP44 DHT item support."""

    def __init__(self, session=None, salt: str = DEFAULT_CATALOG_SALT) -> None:
        backend = LibtorrentBackend()
        self.lt = backend.lt
        self.session = session or self.lt.session(
            {
                "listen_interfaces": "0.0.0.0:0",
                "enable_dht": True,
                "enable_lsd": False,
                "enable_upnp": False,
                "enable_natpmp": False,
            }
        )
        self.salt = salt

    def publish(self, secret_key_b64: str, payload: dict[str, Any]) -> str:
        encoded = canonical_json(payload)
        if len(encoded) > MAX_BEP44_VALUE_BYTES:
            raise CatalogHeadError("catalog head exceeds BEP44 small-value budget")
        private_key, public_key = ed25519_bep44_key_bytes(secret_key_b64)
        self.session.dht_put_mutable_item(private_key, public_key, encoded, self.salt.encode())
        return hashlib.sha1(public_key + self.salt.encode()).hexdigest()

    def request(self, public_key_b64: str) -> None:
        public_key = base64.b64decode(public_key_b64, validate=True)
        self.session.dht_get_mutable_item(public_key, self.salt.encode())

    def read(self, public_key_b64: str, timeout: float = 10.0) -> dict[str, Any] | None:
        """Request and briefly wait for a mutable item alert matching the catalog key."""
        expected_key = base64.b64decode(public_key_b64, validate=True)
        self.request(public_key_b64)
        deadline = time.time() + timeout
        while time.time() < deadline:
            for alert in self.session.pop_alerts():
                if not isinstance(alert, self.lt.dht_mutable_item_alert):
                    continue
                if _wire_bytes(alert.key) != expected_key or _wire_bytes(alert.salt) != self.salt.encode():
                    continue
                item = alert.item
                if hasattr(item, "to_string"):
                    item = item.to_string()
                if isinstance(item, bytes):
                    import json
                    payload = json.loads(item.decode())
                    return validate_catalog_head_payload(payload)
                if isinstance(item, str):
                    import json
                    payload = json.loads(item)
                    return validate_catalog_head_payload(payload)
            time.sleep(0.05)
        return None
