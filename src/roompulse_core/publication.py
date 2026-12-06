"""Publication-queue processing for strict-serverless artifact distribution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .bundles import artifact_storage_token, write_bundle
from .federation import validate_signed_artifact
from .store import NodeStore


def process_publication_queue(
    store: NodeStore,
    bundle_parent: str | Path,
    make_torrents: bool = False,
    torrent_parent: str | Path | None = None,
    include_failed: bool = False,
) -> list[dict[str, Any]]:
    """Export queued validated artifacts into immutable bundles.

    Processing is local and operator-controlled. Failures are recorded per queue item rather
    than stopping later artifacts. Torrents are optional metadata for the libtorrent backend;
    manual bundle export remains the baseline synchronization mode.
    """
    parent = Path(bundle_parent)
    parent.mkdir(parents=True, exist_ok=True)
    torrent_root = Path(torrent_parent) if torrent_parent else parent / "torrents"
    if make_torrents:
        torrent_root.mkdir(parents=True, exist_ok=True)
    results = []
    for entry in store.queue_entries():
        artifact_id = entry["artifact_id"]
        status = entry["status"]
        if status != "queued" and not (include_failed and status == "failed"):
            continue
        result: dict[str, Any] = {"artifact_id": artifact_id, "status": "failed"}
        try:
            artifact = store.get_artifact(artifact_id)
            if artifact is None:
                raise KeyError("queued artifact is missing from catalog")
            if store.artifact_status(artifact_id) != "validated":
                raise ValueError(f"artifact status {store.artifact_status(artifact_id)!r} is not publishable")
            validate_signed_artifact(artifact)
            token = artifact_storage_token(artifact_id)
            bundle = write_bundle(artifact, parent / token)
            result.update({"status": "exported", "bundle_dir": str(bundle)})
            if make_torrents:
                from .torrenting import LibtorrentBackend

                torrent = LibtorrentBackend().create_torrent_file(bundle, torrent_root / f"{token}.torrent")
                result["torrent_path"] = str(torrent)
            store.mark_queue(artifact_id, "exported")
            store.audit(
                "roompulse-publication",
                "artifact-publication-exported",
                {"bundle_dir": str(bundle), "torrent": make_torrents},
                artifact_id,
            )
        except Exception as exc:  # noqa: BLE001 - per-item failure must not stop the queue
            error = f"{type(exc).__name__}: {exc}"[:500]
            store.mark_queue(artifact_id, "failed", error)
            store.audit(
                "roompulse-publication",
                "artifact-publication-failed",
                {"error_type": type(exc).__name__},
                artifact_id,
            )
            result["error"] = error
        results.append(result)
    return results
