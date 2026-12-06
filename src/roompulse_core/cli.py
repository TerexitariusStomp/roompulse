"""RoomPulse prototype command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from .agent import RoomPulseAgentService
from .artifacts import ArtifactContent, SignedArtifact
from .bundles import read_bundle, write_bundle
from .crypto import generate_keypair, sign_content
from .federation import ingest_artifact_bytes, publish_local_artifact
from .store import NodeStore
from .torrenting import LibtorrentBackend, ManualSyncBackend


def current_hour_bucket() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def make_signed_artifact(secret: str, artifact_type: str, payload: dict, license_id: str) -> SignedArtifact:
    from .crypto import public_key_from_secret

    content = ArtifactContent(
        artifact_type=artifact_type,  # type: ignore[arg-type]
        created_bucket=current_hour_bucket(),
        publisher_pubkey=public_key_from_secret(secret),
        license=license_id,
        payload=payload,
    )
    return SignedArtifact.from_content(content, [sign_content(content, secret)])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="roompulse")
    parser.add_argument("--store", default="var/roompulse/catalog.sqlite3")
    parser.add_argument("--agent-scope", default="public-read")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("keygen")

    fuse = sub.add_parser("fuse-metrics")
    fuse.add_argument("metrics_json")

    calibrate = sub.add_parser("calibrate")
    calibrate.add_argument("observations_json")

    experiment = sub.add_parser("experiment-summary")
    experiment.add_argument("observations_json")
    experiment.add_argument("--min-units-per-arm", type=int, default=2)

    head = sub.add_parser("catalog-head-payload")
    head.add_argument("catalog_artifact_id")
    head.add_argument("--catalog-torrent-infohash")
    head.add_argument("--sequence-hint", type=int)

    seed = sub.add_parser("seed-daemon")
    seed.add_argument("--bundle-dir")
    seed.add_argument("--torrent", default="var/roompulse/seeds/seed.torrent")
    seed.add_argument("--state-dir", default="var/roompulse/seeds")
    seed.add_argument("--peer-cache", default="var/roompulse/seeds/peers.json")
    seed.add_argument("--dht-node", action="append", default=[], help="host:port")
    seed.add_argument("--upload-rate-limit", type=int, default=256000)
    seed.add_argument("--download-rate-limit", type=int, default=512000)
    seed.add_argument("--run-seconds", type=float, default=0, help="0 means print startup status and stop")

    publish = sub.add_parser("publish-sample")
    publish.add_argument("--secret", required=True)
    publish.add_argument("--type", default="evidence_bundle")
    publish.add_argument("--license", default="AGPL-3.0-or-later")
    publish.add_argument("--message", default="offline demo aggregate evidence")

    ingest = sub.add_parser("ingest")
    ingest.add_argument("artifact_file")
    ingest.add_argument("--trusted-key", action="append", default=[])
    ingest.add_argument("--trusted-revoker", action="append", default=[])

    export = sub.add_parser("export")
    export.add_argument("artifact_id")
    export.add_argument("bundle_parent")

    imp = sub.add_parser("import-bundle")
    imp.add_argument("bundle_dir")
    imp.add_argument("--trusted-key", action="append", default=[])
    imp.add_argument("--trusted-revoker", action="append", default=[])

    manual = sub.add_parser("manual-export")
    manual.add_argument("bundle_dir")
    manual.add_argument("destination_parent")

    torrent = sub.add_parser("make-torrent")
    torrent.add_argument("bundle_dir")
    torrent.add_argument("output")

    search = sub.add_parser("search")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--limit", type=int, default=20)

    sub.add_parser("queue")
    sub.add_parser("audit")
    sub.add_parser("serve-mcp")
    api = sub.add_parser("serve-api")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8787)
    video = sub.add_parser("analyze-video")
    video.add_argument("url")
    video.add_argument("zones_json")
    video.add_argument("--bpm", type=float)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "keygen":
        secret, public = generate_keypair()
        print(json.dumps({"secret_key_b64": secret, "public_key_b64": public}, indent=2))
        return 0

    if args.command == "fuse-metrics":
        from .fusion import fuse_zone_metrics
        from .inputs import normalize_zone_metrics

        raw = json.loads(Path(args.metrics_json).read_text())
        rows = raw.get("zones", raw) if isinstance(raw, dict) else raw
        fused = fuse_zone_metrics([normalize_zone_metrics(item) for item in rows])
        print(json.dumps([item.model_dump(mode="json") for item in fused], indent=2))
        return 0

    if args.command == "calibrate":
        from .calibration import CalibrationObservation, calibration_summary, fit_venue_calibration

        rows = json.loads(Path(args.observations_json).read_text())
        observations = [CalibrationObservation.model_validate(item) for item in rows]
        profile = fit_venue_calibration(observations)
        print(json.dumps({"profile": profile.model_dump(mode="json"), "summary": calibration_summary(profile)}, indent=2))
        return 0

    if args.command == "experiment-summary":
        from .experimentation import ExperimentObservation, evaluate_experiment

        rows = json.loads(Path(args.observations_json).read_text())
        observations = [ExperimentObservation.model_validate(item) for item in rows]
        print(json.dumps(evaluate_experiment(observations, args.min_units_per_arm), indent=2))
        return 0

    if args.command == "catalog-head-payload":
        from .catalog_head import build_catalog_head_payload

        print(json.dumps(build_catalog_head_payload(
            args.catalog_artifact_id,
            catalog_torrent_infohash=args.catalog_torrent_infohash,
            sequence_hint=args.sequence_hint,
        ), indent=2))
        return 0

    if args.command == "seed-daemon":
        from .torrenting import LibtorrentSeedDaemon

        nodes = []
        for item in args.dht_node:
            host, port = item.rsplit(":", 1)
            nodes.append((host, int(port)))
        daemon = LibtorrentSeedDaemon(
            dht_nodes=nodes,
            upload_rate_limit=args.upload_rate_limit,
            download_rate_limit=args.download_rate_limit,
            peer_cache_path=args.peer_cache,
            state_dir=args.state_dir,
        )
        try:
            restored = daemon.restore_persistent_seeds()
            if args.bundle_dir:
                daemon.seed_bundle(args.bundle_dir, args.torrent)
            if args.run_seconds > 0:
                deadline = time.time() + args.run_seconds
                while time.time() < deadline:
                    daemon.refresh_peer_cache()
                    time.sleep(min(5.0, max(0.1, deadline - time.time())))
            print(json.dumps({"restored_seeds": restored, "status": daemon.status(), "cached_peers": len(daemon.known_peers)}, indent=2))
        finally:
            daemon.stop()
        return 0

    store = NodeStore(args.store)
    try:
        if args.command == "publish-sample":
            artifact = make_signed_artifact(
                args.secret,
                args.type,
                {
                    "summary": args.message,
                    "schema": "aggregate-evidence-demo",
                    "zones": {"dancefloor": {"participation_ratio": 0.62}},
                },
                args.license,
            )
            result = publish_local_artifact(artifact, store)
            print(json.dumps(result.__dict__, indent=2))
        elif args.command == "ingest":
            data = Path(args.artifact_file).read_bytes()
            result = ingest_artifact_bytes(data, store, set(args.trusted_key), trusted_revokers=set(args.trusted_revoker))
            print(json.dumps(result.__dict__, indent=2))
        elif args.command == "export":
            artifact = store.get_artifact(args.artifact_id)
            if artifact is None:
                raise KeyError("unknown artifact")
            out = write_bundle(artifact, Path(args.bundle_parent) / artifact.artifact_id[:16])
            print(str(out))
        elif args.command == "import-bundle":
            artifact = read_bundle(args.bundle_dir)
            result = ingest_artifact_bytes(
                artifact.to_json_bytes(), store, set(args.trusted_key), trusted_revokers=set(args.trusted_revoker)
            )
            print(json.dumps(result.__dict__, indent=2))
        elif args.command == "manual-export":
            print(str(ManualSyncBackend().export_bundle(args.bundle_dir, args.destination_parent)))
        elif args.command == "make-torrent":
            out = LibtorrentBackend().create_torrent_file(args.bundle_dir, args.output)
            print(str(out))
        elif args.command == "search":
            print(json.dumps(store.search(args.query, args.limit), indent=2))
        elif args.command == "queue":
            print(json.dumps(store.queue_entries(), indent=2))
        elif args.command == "audit":
            print(json.dumps(store.audit_entries(), indent=2))
        elif args.command == "serve-mcp":
            from .mcp_server import serve_stdio

            serve_stdio(RoomPulseAgentService(store, default_scope=args.agent_scope))
        elif args.command == "serve-api":
            import uvicorn

            from .api import create_app

            uvicorn.run(create_app(store), host=args.host, port=args.port, log_level="warning")
        elif args.command == "analyze-video":
            from .perception import RectZone, RTSPMotionSource

            zones_raw = json.loads(Path(args.zones_json).read_text())
            zones = [RectZone.model_validate(item) for item in zones_raw]
            metrics = RTSPMotionSource(args.url, zones).read_once(args.bpm)
            print(json.dumps([item.model_dump(mode="json") for item in metrics], indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI converts failures into exit status
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
