"""Torrent backend boundary.

Manual copy/export is always available and is the baseline strict-offline mode. The
libtorrent backend is optional because Python packaging support varies by platform.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .bundles import copy_bundle
from .io_utils import read_json_bounded
from .network_utils import validate_host_port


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
        files = lt.list_files(str(root))
        creator = lt.create_torrent(files)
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

    def __init__(self, listen_port: int = 0, dht_nodes: list[tuple[str, int]] | None = None, upload_rate_limit: int = 256000, download_rate_limit: int = 512000, peer_cache_path: str | Path | None = None, state_dir: str | Path | None = None) -> None:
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
            self.session.add_dht_node(validate_host_port(host, port))
        self.handles = []
        self.peer_cache_path = Path(peer_cache_path) if peer_cache_path else None
        self.state_dir = Path(state_dir) if state_dir else None
        if not 1 <= int(upload_rate_limit) <= 100 * 1024 * 1024 or not 1 <= int(download_rate_limit) <= 100 * 1024 * 1024:
            raise ValueError("torrent rate limits must be 1..100 MiB/s")
        self.upload_rate_limit = int(upload_rate_limit)
        self.download_rate_limit = int(download_rate_limit)
        self.known_peers: list[tuple[str, int]] = []
        if self.peer_cache_path and self.peer_cache_path.exists():
            raw_peers = read_json_bounded(self.peer_cache_path, 65536)
            self.known_peers = []
            for item in raw_peers[:512] if isinstance(raw_peers, list) else []:
                try:
                    self.known_peers.append(validate_host_port(str(item[0]), int(item[1])))
                except (IndexError, TypeError, ValueError):
                    continue
        self.manifest_path = self.state_dir / "seeds.json" if self.state_dir else None
        if self.state_dir:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.state_dir, 0o700)
            except OSError:
                pass
            (self.state_dir / "torrents").mkdir(parents=True, exist_ok=True)

    def seed_bundle(self, bundle_dir: str | Path, torrent_path: str | Path, remember: bool = True) -> object:
        torrent = LibtorrentBackend().create_torrent_file(bundle_dir, torrent_path)
        params = self.lt.add_torrent_params()
        params.ti = self.lt.torrent_info(str(torrent))
        params.save_path = str(Path(bundle_dir).resolve().parent)
        params.flags |= self.lt.torrent_flags.seed_mode
        handle = self.session.add_torrent(params)
        self.handles.append(handle)
        for peer in self.known_peers:
            handle.connect_peer(peer)
        if remember:
            self.remember_seed(bundle_dir, torrent)
        return handle

    def remember_seed(self, bundle_dir: str | Path, torrent_path: str | Path) -> None:
        if not self.state_dir or not self.manifest_path:
            return
        bundle_dir = Path(bundle_dir).resolve()
        torrent_path = Path(torrent_path).resolve()
        safe_name = "".join(char if char.isalnum() or char in "._-" else "_" for char in bundle_dir.name)
        persisted_torrent = self.state_dir / "torrents" / f"{safe_name}.torrent"
        shutil.copyfile(torrent_path, persisted_torrent)
        entries = []
        if self.manifest_path.exists():
            entries = read_json_bounded(self.manifest_path, 262144)
        entries = [entry for entry in entries if entry.get("bundle_dir") != str(bundle_dir)]
        entries.append({"bundle_dir": str(bundle_dir), "torrent_path": str(persisted_torrent)})
        self.manifest_path.write_text(json.dumps(entries, indent=2, sort_keys=True))

    def restore_persistent_seeds(self) -> int:
        if not self.state_dir or not self.manifest_path or not self.manifest_path.exists():
            return 0
        restored = 0
        for entry in read_json_bounded(self.manifest_path, 262144):
            bundle_dir = Path(entry["bundle_dir"])
            torrent_path = Path(entry["torrent_path"])
            if bundle_dir.exists() and torrent_path.exists():
                self.seed_bundle(bundle_dir, torrent_path, remember=False)
                restored += 1
        return restored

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
        peer = validate_host_port(host, port)
        if peer not in self.known_peers:
            self.known_peers.append(peer)
        for handle in self.handles:
            handle.connect_peer(peer)

    def refresh_peer_cache(self) -> int:
        """Collect currently connected peer endpoints for later direct-peer recovery."""
        count = 0
        for handle in self.handles:
            try:
                peer_info = handle.get_peer_info()
            except RuntimeError:
                continue
            for peer in peer_info:
                try:
                    host, port = peer.ip
                except (AttributeError, TypeError, ValueError):
                    continue
                try:
                    endpoint = validate_host_port(str(host), int(port))
                except ValueError:
                    continue
                if endpoint not in self.known_peers:
                    self.known_peers.append(endpoint)
                count += 1
        self.save_peer_cache()
        return count

    def restore_cached_peers(self) -> int:
        connected = 0
        for peer in self.known_peers:
            for handle in self.handles:
                handle.connect_peer(peer)
                connected += 1
        return connected

    def set_rate_limits(self, upload_rate_limit: int, download_rate_limit: int) -> None:
        if not 1 <= int(upload_rate_limit) <= 100 * 1024 * 1024 or not 1 <= int(download_rate_limit) <= 100 * 1024 * 1024:
            raise ValueError("torrent rate limits must be 1..100 MiB/s")
        self.upload_rate_limit = int(upload_rate_limit)
        self.download_rate_limit = int(download_rate_limit)
        settings = self.session.get_settings()
        settings["upload_rate_limit"] = self.upload_rate_limit
        settings["download_rate_limit"] = self.download_rate_limit
        self.session.apply_settings(settings)

    def set_seeding_paused(self, paused: bool) -> None:
        for handle in self.handles:
            if paused:
                handle.pause()
            else:
                handle.resume()

    def apply_resource_decision(self, decision) -> dict[str, object]:
        """Apply ResourceGovernor output to background torrent work."""
        if decision.pause_seeding:
            self.set_seeding_paused(True)
            return {"seeding_paused": True, "mode": decision.mode.value}
        self.set_seeding_paused(False)
        self.set_rate_limits(self.upload_rate_limit, self.download_rate_limit)
        return {"seeding_paused": False, "mode": decision.mode.value}

    def save_peer_cache(self) -> None:
        if self.peer_cache_path:
            self.peer_cache_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.peer_cache_path.parent, 0o700)
            except OSError:
                pass
            self.peer_cache_path.write_text(json.dumps(self.known_peers))
            try:
                os.chmod(self.peer_cache_path, 0o600)
            except OSError:
                pass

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
