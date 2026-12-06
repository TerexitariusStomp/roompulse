"""Typed local node configuration.

Configuration is local operational policy only. It must never weaken the strict-serverless
or public-anonymized artifact constraints.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

DEFAULT_DATA_DIR = Path("var/roompulse")


def validate_public_key(value: str) -> str:
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception as exc:
        raise ValueError("public keys must be base64") from exc
    if len(raw) != 32:
        raise ValueError("public keys must decode to 32 bytes")
    return value


class ResourceBudgetsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_seed_kibps: int = Field(default=256, ge=1, le=1024 * 1024)
    max_disk_mib: int = Field(default=2048, ge=64)
    pause_when_host_busy: bool = True


class TrustConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_signatures: Literal[True] = True
    accepted_signers: list[str] = Field(default_factory=list)
    accepted_validators: list[str] = Field(default_factory=list)
    trusted_revokers: list[str] = Field(default_factory=list)
    validator_quorum: int = Field(default=1, ge=1, le=100)
    max_artifact_age_hours: int | None = Field(default=None, ge=1)

    @field_validator("accepted_signers", "accepted_validators", "trusted_revokers")
    @classmethod
    def valid_keys(cls, values: list[str]) -> list[str]:
        return [validate_public_key(value) for value in values]


class AgentPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_scope: Literal["public-read", "validator", "contributor", "venue-operator"] = "public-read"
    allow_venue_local_state: Literal[False] = False


class APIConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = Field(default=8787, ge=1, le=65535)
    operator_token_file: Path | None = None
    allow_unauthenticated_loopback: bool = False
    tls_certfile: Path | None = None
    tls_keyfile: Path | None = None
    max_body_bytes: int = Field(default=65536, ge=1024, le=1024 * 1024)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10000)
    control_rate_limit_per_minute: int = Field(default=12, ge=1, le=1000)


class NetworkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dht_nodes: list[str] = Field(default_factory=list)

    @field_validator("dht_nodes")
    @classmethod
    def valid_nodes(cls, values: list[str]) -> list[str]:
        for value in values:
            host, separator, port = value.rpartition(":")
            if not separator or not host or not port.isdigit() or not 1 <= int(port) <= 65535:
                raise ValueError("dht_nodes entries must use host:port")
        return values


class NodeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str = Field(default="roompulse-node", min_length=1, max_length=120)
    data_dir: Path = DEFAULT_DATA_DIR
    strict_serverless: Literal[True] = True
    publication_default: Literal["public-anonymized-only"] = "public-anonymized-only"
    resource_budgets: ResourceBudgetsConfig = Field(default_factory=ResourceBudgetsConfig)
    trust: TrustConfig = Field(default_factory=TrustConfig)
    agent_plugin: AgentPluginConfig = Field(default_factory=AgentPluginConfig)
    api: APIConfig = Field(default_factory=APIConfig)
    network: NetworkConfig = Field(default_factory=NetworkConfig)


def _resolve_path(path: Path | None, base_dir: Path) -> Path | None:
    if path is None or path.is_absolute():
        return path
    return (base_dir / path).resolve()


def load_node_config(path: str | Path | None = None) -> NodeConfig:
    """Load a strict typed YAML config, rejecting unknown or constraint-weakening keys."""
    if path is None:
        return NodeConfig()
    config_path = Path(path)
    raw = yaml.safe_load(config_path.read_text())
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise TypeError("node config must be a YAML mapping")
    config = NodeConfig.model_validate(raw)
    base = config_path.resolve().parent
    config.data_dir = _resolve_path(config.data_dir, base) or config.data_dir
    config.api.operator_token_file = _resolve_path(config.api.operator_token_file, base)
    config.api.tls_certfile = _resolve_path(config.api.tls_certfile, base)
    config.api.tls_keyfile = _resolve_path(config.api.tls_keyfile, base)
    return config


def read_operator_token(token_file: str | Path | None = None) -> str | None:
    """Read an operator token from file or `ROOMPULSE_OPERATOR_TOKEN` without logging it."""
    if token_file is not None:
        path = Path(token_file)
        token = path.read_text().strip()
        if not 16 <= len(token) <= 256 or any(char.isspace() for char in token):
            raise ValueError("operator token must be 16..256 non-whitespace characters")
        mode = path.stat().st_mode & 0o777
        if mode & 0o077:
            raise ValueError(f"operator token file must not be readable by group/others: {path}")
        return token
    token = os.environ.get("ROOMPULSE_OPERATOR_TOKEN")
    if token is not None and (not 16 <= len(token) <= 256 or any(char.isspace() for char in token)):
        raise ValueError("ROOMPULSE_OPERATOR_TOKEN must be 16..256 non-whitespace characters")
    return token
