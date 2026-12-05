"""Immutable artifact bundle export/import."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .artifacts import SignedArtifact, b64_sha256_bytes, canonical_json

BUNDLE_FORMAT = "roompulse.bundle.v1"


def write_bundle(artifact: SignedArtifact, bundle_dir: str | Path) -> Path:
    root = Path(bundle_dir)
    if root.exists():
        if not root.is_dir():
            raise ValueError(f"bundle path exists and is not a directory: {root}")
        shutil.rmtree(root)
    root.mkdir(parents=True)
    artifact_bytes = artifact.to_json_bytes()
    (root / "artifact.json").write_bytes(artifact_bytes)
    files = [
        {
            "path": "artifact.json",
            "sha256_b64": b64_sha256_bytes(artifact_bytes),
            "size": len(artifact_bytes),
        }
    ]
    manifest = {
        "format": BUNDLE_FORMAT,
        "artifact_id": artifact.artifact_id,
        "artifact_type": artifact.content.artifact_type,
        "files": files,
    }
    (root / "manifest.json").write_bytes(canonical_json(manifest))
    return root


def read_bundle(bundle_dir: str | Path) -> SignedArtifact:
    root = Path(bundle_dir)
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("format") != BUNDLE_FORMAT:
        raise ValueError("unsupported bundle format")
    artifact_bytes = (root / "artifact.json").read_bytes()
    expected = next((f for f in manifest["files"] if f["path"] == "artifact.json"), None)
    if expected is None or expected["sha256_b64"] != b64_sha256_bytes(artifact_bytes):
        raise ValueError("bundle artifact hash mismatch")
    artifact = SignedArtifact.from_json_bytes(artifact_bytes)
    if artifact.artifact_id != manifest["artifact_id"]:
        raise ValueError("bundle artifact id mismatch")
    return artifact


def copy_bundle(bundle_dir: str | Path, destination_parent: str | Path) -> Path:
    src = Path(bundle_dir)
    dest = Path(destination_parent) / src.name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    return dest
