"""Torrent backend boundary.

Manual copy/export is always available and is the baseline strict-offline mode. The
libtorrent backend is optional because Python packaging support varies by platform.
"""

from __future__ import annotations

from pathlib import Path

from .bundles import copy_bundle


class ManualSyncBackend:
    name = "manual-file-sync"

    def export_bundle(self, bundle_dir: str | Path, destination_parent: str | Path) -> Path:
        return copy_bundle(bundle_dir, destination_parent)


class LibtorrentBackend:
    name = "libtorrent-dht"

    def __init__(self) -> None:
        try:
            import libtorrent as lt  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "libtorrent Python bindings are not installed; use ManualSyncBackend "
                "or install platform-appropriate libtorrent bindings"
            ) from exc
        self.lt = lt

    def create_torrent_file(self, bundle_dir: str | Path, output: str | Path) -> Path:
        """Create a trackerless torrent file for a bundle directory.

        This is intentionally small scaffolding; production seeding policy, v2-only profile,
        bandwidth caps, peer persistence, and DHT health reporting belong in a daemon.
        """
        lt = self.lt
        root = Path(bundle_dir).resolve()
        fs = lt.file_storage()
        lt.add_files(fs, str(root))
        creator = lt.create_torrent(fs)
        creator.set_creator("RoomPulse strict-serverless node")
        parent = str(root.parent)
        lt.set_piece_hashes(creator, parent)
        data = lt.bencode(creator.generate())
        out = Path(output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return out
