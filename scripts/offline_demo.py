#!/usr/bin/env python3
"""Two-node offline/manual synchronization demo."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from roompulse_core.artifacts import ArtifactContent, SignedArtifact
from roompulse_core.bundles import artifact_storage_token, write_bundle
from roompulse_core.crypto import generate_keypair, sign_content
from roompulse_core.federation import ingest_artifact_bytes, publish_local_artifact
from roompulse_core.store import NodeStore
from roompulse_core.torrenting import ManualSyncBackend


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="roompulse-demo-"))
    try:
        secret, public = generate_keypair()
        content = ArtifactContent(
            artifact_type="evidence_bundle",
            created_bucket="2026-01-02T03",
            publisher_pubkey=public,
            license="AGPL-3.0-or-later",
            payload={
                "summary": "demo aggregate evidence bundle",
                "zones": {"dancefloor": {"participation_ratio": 0.64}},
                "transformation_note": "synthetic demo data only",
            },
        )
        artifact = SignedArtifact.from_content(content, [sign_content(content, secret)])

        node_a = NodeStore(work / "node-a.sqlite3")
        node_b = NodeStore(work / "node-b.sqlite3")
        publish_local_artifact(artifact, node_a)
        bundle = write_bundle(artifact, work / "bundle" / artifact_storage_token(artifact.artifact_id)[:12])
        replicated = ManualSyncBackend().export_bundle(bundle, work / "node-b-inbox")
        result = ingest_artifact_bytes(
            (replicated / "artifact.json").read_bytes(), node_b, {public}
        )
        print(f"artifact: {artifact.artifact_id}")
        print(f"manual replica: {replicated}")
        print(f"node B ingest: {result.status} — {result.reason}")
        print(f"node A queue entries: {len(node_a.queue_entries())}")
        print(f"node B catalog entries: {len(node_b.search())}")
        node_a.close()
        node_b.close()
        return 0 if result.status == "validated" else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
