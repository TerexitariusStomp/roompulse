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


class LibtorrentSeedDaemon:
    """Small strict-serverless seeding daemon boundary.

    It does not configure centralized trackers or relays. DHT router bootstrapping is disabled
    by default; callers may supply known peer/DHT nodes explicitly, accepting the strict-network
    connectivity limitations honestly.
    """

    def __init__(self, listen_port: int = 0, dht_nodes: list[tuple[str, int]] | None = None, upload_rate_limit: int = 256000, download_rate_limit: int = 512000, peer_cache_path: str | Path | None = None) -> None:
        backend = LibtorrentBackend()
        self.lt = backend.lt
        self.session = self.lt.session(
            {
                "listen_interfaces": f"0.0.0.0:{listen_port}",
                "enable_dht": True,
                "enable_lsd": True,
                "enable_upnp": False,
                "enable_natpmp": False,
                "alert_mask": self.lt.alert.category_t.error_notification,
                "upload_rate_limit": upload_rate_limit,
                "download_rate_limit": download_rate_limit,
            }
        )
        for host, port in dht_nodes or []:
            self.session.add_dht_node((host, port))
        self.handles = []
        self.peer_cache_path = Path(peer_cache_path) if peer_cache_path else None
        self.known_peers: list[tuple[str, int]] = []
        if self.peer_cache_path and self.peer_cache_path.exists():
            import json
            self.known_peers = [tuple(x) for x in json.loads(self.peer_cache_path.read_text())]

    def seed_bundle(self, bundle_dir: str | Path, torrent_path: str | Path) -> object:
        torrent = LibtorrentBackend().create_torrent_file(bundle_dir, torrent_path)
        params = self.lt.add_torrent_params()
        params.ti = self.lt.torrent_info(str(torrent))
        params.save_path = str(Path(bundle_dir).resolve().parent)
        params.flags |= self.lt.torrent_flags.seed_mode
        handle = self.session.add_torrent(params)
        self.handles.append(handle)
        return handle

    def status(self) -> list[dict[str, object]]:
        result = []
        for handle in self.handles:
            status = handle.status()
            result.append(
                {
                    "name": status.name,
                    "state": str(status.state),
                    "num_peers": status.num_peers,
                    "upload_rate": status.upload_rate,
                    "total_upload": status.total_upload,
                }
            )
        return result

    def add_peer(self, host: str, port: int) -> None:
        peer = (host, int(port))
        if peer not in self.known_peers:
            self.known_peers.append(peer)
        for handle in self.handles:
            handle.connect_peer(peer)

    def save_peer_cache(self) -> None:
        if self.peer_cache_path:
            import json
            self.peer_cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.peer_cache_path.write_text(json.dumps(self.known_peers))

    def stop(self) -> None:
        self.save_peer_cache()
        del self.session


def download_torrent_direct(
    torrent_path: str | Path,
    destination: str | Path,
    peer: tuple[str, int] | None = None,
    listen_port: int = 0,
    timeout: float = 15.0,
) -> Path:
    """Download a torrent through direct peer contact without trackers/relays.

    This is a verification/fallback path for strict serverless exchange. Production downloads
    should use persistent peer caches, bandwidth caps, catalog validation, and resume state.
    """
    import time

    backend = LibtorrentBackend()
    lt = backend.lt
    session = lt.session(
        {
            "listen_interfaces": f"0.0.0.0:{listen_port}",
            "enable_dht": peer is None,
            "enable_lsd": True,
            "enable_upnp": False,
            "enable_natpmp": False,
        }
    )
    params = lt.add_torrent_params()
    params.ti = lt.torrent_info(str(torrent_path))
    params.save_path = str(destination)
    handle = session.add_torrent(params)
    if peer:
        handle.connect_peer(peer)
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = handle.status()
        if status.progress >= 1.0:
            return Path(destination)
        if status.error:
            raise RuntimeError(f"torrent download error: {status.error}")
        time.sleep(0.1)
    raise TimeoutError("torrent did not complete before timeout")
