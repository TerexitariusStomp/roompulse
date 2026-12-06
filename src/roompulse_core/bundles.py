"""Immutable artifact bundle export/import."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from .artifacts import MAX_ARTIFACT_BYTES, SignedArtifact, b64_sha256_bytes, canonical_json
from .io_utils import read_bytes_bounded, read_text_bounded

BUNDLE_FORMAT = "roompulse.bundle.v1"


def artifact_storage_token(artifact_id: str) -> str:
    """Filesystem-safe deterministic token for artifact bundle/torrent paths."""
    return hashlib.sha256(artifact_id.encode("utf-8")).hexdigest()


def _existing_bundle_matches(root: Path, artifact: SignedArtifact) -> bool:
    try:
        existing = read_bundle(root)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return existing.artifact_id == artifact.artifact_id


def write_bundle(artifact: SignedArtifact, bundle_dir: str | Path) -> Path:
    root = Path(bundle_dir)
    if root.exists():
        if not root.is_dir():
            raise ValueError(f"bundle path exists and is not a directory: {root}")
        if any(root.iterdir()):
            if _existing_bundle_matches(root, artifact):
                return root
            raise FileExistsError(f"refusing to overwrite non-matching bundle directory: {root}")
    else:
        root.mkdir(parents=True)
    artifact_bytes = artifact.to_json_bytes()
    artifact_tmp = root / ".artifact.json.tmp"
    artifact_tmp.write_bytes(artifact_bytes)
    os.replace(artifact_tmp, root / "artifact.json")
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
    manifest_tmp = root / ".manifest.json.tmp"
    manifest_tmp.write_bytes(canonical_json(manifest))
    os.replace(manifest_tmp, root / "manifest.json")
    return root


def read_bundle(bundle_dir: str | Path) -> SignedArtifact:
    root = Path(bundle_dir)
    manifest = json.loads(read_text_bounded(root / "manifest.json", 65536))
    if not isinstance(manifest, dict) or manifest.get("format") != BUNDLE_FORMAT:
        raise ValueError("unsupported bundle format")
    artifact_bytes = read_bytes_bounded(root / "artifact.json", MAX_ARTIFACT_BYTES)
    files = manifest.get("files")
    if not isinstance(files, list):
        raise TypeError("bundle manifest files must be a list")
    expected = next((f for f in files if isinstance(f, dict) and f.get("path") == "artifact.json"), None)
    if (
        expected is None
        or expected.get("sha256_b64") != b64_sha256_bytes(artifact_bytes)
        or int(expected.get("size", -1)) != len(artifact_bytes)
    ):
        raise ValueError("bundle artifact hash mismatch")
    artifact = SignedArtifact.from_json_bytes(artifact_bytes)
    if artifact.artifact_id != manifest.get("artifact_id"):
        raise ValueError("bundle artifact id mismatch")
    return artifact


def copy_bundle(bundle_dir: str | Path, destination_parent: str | Path) -> Path:
    src = Path(bundle_dir)
    dest = Path(destination_parent) / src.name
    if dest.exists():
        try:
            same_artifact = read_bundle(dest).artifact_id == read_bundle(src).artifact_id
        except (OSError, ValueError, KeyError, TypeError):
            same_artifact = False
        if same_artifact:
            return dest
        raise FileExistsError(f"refusing to overwrite existing bundle destination: {dest}")
    dest.mkdir(parents=True)
    for name in ("artifact.json", "manifest.json"):
        shutil.copyfile(src / name, dest / name)
    return dest
