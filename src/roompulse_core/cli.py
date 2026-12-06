"""RoomPulse prototype command-line interface."""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import secrets
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from .agent import RoomPulseAgentService
from .artifacts import ArtifactContent, SignedArtifact
from .bundles import read_bundle, write_bundle
from .config import load_node_config, read_operator_token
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


def _write_secret_key(path: str, secret: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(secret + "\n")


def _read_secret(secret: str | None, secret_file: str | None) -> str:
    if secret and secret_file:
        raise ValueError("use either --secret or --secret-file, not both")
    if secret_file:
        secret_path = Path(secret_file)
        if secret_path.stat().st_mode & 0o077:
            raise ValueError("secret key file must not be readable by group/others")
        value = secret_path.read_text().strip()
    else:
        value = secret or ""
    if not value:
        raise ValueError("a signing secret is required; prefer --secret-file")
    raw = base64.b64decode(value, validate=True)
    if len(raw) != 32:
        raise ValueError("secret key must be a base64-encoded 32-byte Ed25519 seed")
    return value


def _loopback_host(host: str) -> bool:
    if host in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="roompulse")
    parser.add_argument("--config", help="strict YAML node configuration")
    parser.add_argument("--store")
    parser.add_argument("--agent-scope")
    sub = parser.add_subparsers(dest="command", required=True)

    keygen = sub.add_parser("keygen")
    keygen.add_argument("--secret-out", help="write secret key to a new 0600 file instead of printing it")
    operator_key = sub.add_parser("generate-operator-token")
    operator_key.add_argument("--out", help="write token to a new 0600 file instead of printing it")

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
    seed.add_argument("--torrent")
    seed.add_argument("--state-dir")
    seed.add_argument("--peer-cache")
    seed.add_argument("--dht-node", action="append", default=[], help="host:port")
    seed.add_argument("--upload-rate-limit", type=int)
    seed.add_argument("--download-rate-limit", type=int)
    seed.add_argument("--run-seconds", type=float, default=0, help="0 means print startup status and stop")

    publish = sub.add_parser("publish-sample")
    publish.add_argument("--secret")
    publish.add_argument("--secret-file", help="0600 file containing the base64 secret key")
    publish.add_argument("--type", default="evidence_bundle")
    publish.add_argument("--license", default="AGPL-3.0-or-later")
    publish.add_argument("--message", default="offline demo aggregate evidence")

    ingest = sub.add_parser("ingest")
    ingest.add_argument("artifact_file")
    ingest.add_argument("--trusted-key", action="append", default=[])
    ingest.add_argument("--trusted-revoker", action="append", default=[])

    validate_model = sub.add_parser("publish-validation")
    validate_model.add_argument("target_artifact_id")
    validate_model.add_argument("--result", choices=["pass", "fail", "inconclusive"], required=True)
    validate_model.add_argument("--metrics-json")
    validate_model.add_argument("--secret")
    validate_model.add_argument("--secret-file", help="0600 file containing the base64 secret key")
    aggregate_models = sub.add_parser("aggregate-models")
    aggregate_models.add_argument("--include-rejected", action="store_true")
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
    sub.add_parser("emergency-stop")
    sub.add_parser("release-emergency-stop")
    backup = sub.add_parser("backup-store")
    backup.add_argument("destination")
    control_daemon = sub.add_parser("control-daemon")
    control_daemon.add_argument("--metrics-json", action="append", default=[], help="zone metrics JSON file source; repeatable")
    control_daemon.add_argument("--mqtt-host", help="MQTT host for zone metrics")
    control_daemon.add_argument("--mqtt-port", type=int, default=1883)
    control_daemon.add_argument("--mqtt-topic", help="MQTT topic carrying aggregate zone metrics")
    control_daemon.add_argument("--context-json", help="static environmental context JSON")
    control_daemon.add_argument("--interval", type=float, default=5.0)
    control_daemon.add_argument("--max-input-age", type=float, default=30.0)
    control_daemon.add_argument("--playback-command-cooldown", type=float, default=30.0)
    control_daemon.add_argument("--iterations", type=int, default=0, help="0 means run until stopped")
    control_daemon.add_argument("--virtualdj-mapping", help="explicit validated VirtualDJ semantic mapping JSON")
    control_daemon.add_argument("--virtualdj-url", default="http://127.0.0.1:8080")
    control_daemon.add_argument("--mixxx-mapping", help="explicit validated Mixxx OSC mapping JSON")
    control_daemon.add_argument("--mixxx-host", default="127.0.0.1")
    control_daemon.add_argument("--mixxx-port", type=int, default=8000)
    control_daemon.add_argument("--lighting-mapping", help="explicit validated Art-Net lighting mapping JSON")
    control_daemon.add_argument("--lighting-host", default="127.0.0.1")
    control_daemon.add_argument("--lighting-port", type=int, default=6454)
    process_queue = sub.add_parser("process-queue")
    process_queue.add_argument("bundle_parent")
    process_queue.add_argument("--torrents", action="store_true")
    process_queue.add_argument("--torrent-parent")
    process_queue.add_argument("--include-failed", action="store_true")
    sub.add_parser("audit")
    sub.add_parser("serve-mcp")
    api = sub.add_parser("serve-api")
    api.add_argument("--host")
    api.add_argument("--port", type=int)
    api.add_argument("--operator-token-file")
    api.add_argument("--allow-unauthenticated-loopback", action="store_true")
    api.add_argument("--tls-certfile")
    api.add_argument("--tls-keyfile")
    video = sub.add_parser("analyze-video")
    video.add_argument("url")
    video.add_argument("zones_json")
    video.add_argument("--bpm", type=float)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_node_config(args.config)
    except Exception as exc:  # noqa: BLE001 - CLI converts config failures into exit status
        print(f"error: invalid node config: {exc}", file=sys.stderr)
        return 2
    if args.command == "keygen":
        secret, public = generate_keypair()
        if args.secret_out:
            try:
                _write_secret_key(args.secret_out, secret)
            except FileExistsError:
                print(f"error: secret key file already exists: {args.secret_out}", file=sys.stderr)
                return 2
            print(json.dumps({"secret_key_file": args.secret_out, "public_key_b64": public}, indent=2))
        else:
            print(json.dumps({"secret_key_b64": secret, "public_key_b64": public}, indent=2))
        return 0

    if args.command == "generate-operator-token":
        token = secrets.token_urlsafe(32)
        if args.out:
            try:
                _write_secret_key(args.out, token)
            except FileExistsError:
                print(f"error: operator token file already exists: {args.out}", file=sys.stderr)
                return 2
            print(json.dumps({"operator_token_file": args.out}, indent=2))
        else:
            print(json.dumps({"operator_token": token}, indent=2))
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

        configured_nodes = args.dht_node or config.network.dht_nodes
        nodes = []
        for item in configured_nodes:
            host, port = item.rsplit(":", 1)
            nodes.append((host, int(port)))
        state_dir = Path(args.state_dir) if args.state_dir else config.data_dir / "seeds"
        torrent_path = args.torrent or str(state_dir / "seed.torrent")
        peer_cache = args.peer_cache or str(state_dir / "peers.json")
        upload_limit = args.upload_rate_limit or config.resource_budgets.max_seed_kibps * 1024
        download_limit = args.download_rate_limit or upload_limit * 2
        daemon = LibtorrentSeedDaemon(
            dht_nodes=nodes,
            upload_rate_limit=upload_limit,
            download_rate_limit=download_limit,
            peer_cache_path=peer_cache,
            state_dir=state_dir,
        )
        try:
            restored = daemon.restore_persistent_seeds()
            if args.bundle_dir:
                daemon.seed_bundle(args.bundle_dir, torrent_path)
            if args.run_seconds > 0:
                deadline = time.time() + args.run_seconds
                while time.time() < deadline:
                    daemon.refresh_peer_cache()
                    time.sleep(min(5.0, max(0.1, deadline - time.time())))
            print(json.dumps({"restored_seeds": restored, "status": daemon.status(), "cached_peers": len(daemon.known_peers)}, indent=2))
        finally:
            daemon.stop()
        return 0

    store_path = Path(args.store) if args.store else config.data_dir / "catalog.sqlite3"
    store = NodeStore(store_path)
    try:
        if args.command == "publish-sample":
            artifact = make_signed_artifact(
                _read_secret(args.secret, args.secret_file),
                args.type,
                {
                    "summary": args.message,
                    "schema": "aggregate-evidence-demo",
                    "zones": {"dancefloor": {"participation_ratio": 0.62}},
                },
                args.license,
            )
            result = publish_local_artifact(artifact, store, trusted_revokers=set(config.trust.trusted_revokers))
            print(json.dumps(result.__dict__, indent=2))
        elif args.command == "ingest":
            data = Path(args.artifact_file).read_bytes()
            result = ingest_artifact_bytes(data, store, set(args.trusted_key or config.trust.accepted_signers), trusted_revokers=set(args.trusted_revoker or config.trust.trusted_revokers))
            print(json.dumps(result.__dict__, indent=2))
        elif args.command == "publish-validation":
            from .io_utils import read_json_bounded
            from .validation import create_validation_attestation

            metrics = read_json_bounded(args.metrics_json) if args.metrics_json else {}
            if not isinstance(metrics, dict):
                raise ValueError("validation metrics JSON must be an object")
            artifact = create_validation_attestation(
                _read_secret(args.secret, args.secret_file), args.target_artifact_id, args.result, metrics
            )
            result = publish_local_artifact(artifact, store, trusted_revokers=set(config.trust.trusted_revokers))
            print(json.dumps(result.__dict__, indent=2))
        elif args.command == "aggregate-models":
            from .federated import aggregate_model_artifacts
            from .trust import TrustPolicy, select_adopted_model_artifacts

            policy = TrustPolicy(
                accepted_publishers=set(config.trust.accepted_signers),
                accepted_validators=set(config.trust.accepted_validators),
                trusted_revokers=set(config.trust.trusted_revokers),
                validator_quorum=config.trust.validator_quorum,
                max_artifact_age_hours=config.trust.max_artifact_age_hours,
            )
            adopted, rejected = select_adopted_model_artifacts(
                [artifact for artifact in store.artifacts_of_type("model_update") if store.artifact_status(artifact.artifact_id) == "validated"],
                store.artifacts_of_type("validation_attestation"),
                store.artifacts_of_type("revocation"),
                policy,
            )
            if adopted:
                output = aggregate_model_artifacts(adopted)
            else:
                output = {
                    "aggregation": "coordinatewise-median",
                    "input_updates": 0,
                    "skipped_artifacts": 0,
                    "parameters": {},
                    "robustness_note": "no trusted quorum-approved model updates were adopted",
                }
            output["adopted_updates"] = len(adopted)
            if args.include_rejected:
                output["rejected"] = [
                    {"artifact_id": artifact_id, "reason": decision.reason, "validator_count": decision.validator_count}
                    for artifact_id, decision in rejected
                ]
            print(json.dumps(output, indent=2))
        elif args.command == "export":
            artifact = store.get_artifact(args.artifact_id)
            if artifact is None:
                raise KeyError("unknown artifact")
            from .bundles import artifact_storage_token

            out = write_bundle(artifact, Path(args.bundle_parent) / artifact_storage_token(artifact.artifact_id))
            print(str(out))
        elif args.command == "import-bundle":
            artifact = read_bundle(args.bundle_dir)
            result = ingest_artifact_bytes(
                artifact.to_json_bytes(), store, set(args.trusted_key or config.trust.accepted_signers), trusted_revokers=set(args.trusted_revoker or config.trust.trusted_revokers)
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
        elif args.command == "emergency-stop":
            from .control_loop import EMERGENCY_STOP_KEY

            store.set_node_state(EMERGENCY_STOP_KEY, "engaged")
            store.audit("operator-cli", "emergency-stop-engaged", {"source": "operator-cli"})
            print(json.dumps({"engaged": True}, indent=2))
        elif args.command == "release-emergency-stop":
            from .control_loop import EMERGENCY_STOP_KEY

            store.set_node_state(EMERGENCY_STOP_KEY, "released")
            store.audit("operator-cli", "emergency-stop-released", {"source": "operator-cli"})
            print(json.dumps({"engaged": False}, indent=2))
        elif args.command == "backup-store":
            print(str(store.backup_to(args.destination)))
        elif args.command == "control-daemon":
            import math

            from .control_loop import EMERGENCY_STOP_KEY, run_control_step
            from .fusion import read_fused_zone_metrics
            from .inputs import StaticJSONMetricsSource
            from .io_utils import read_json_bounded
            from .lighting import ArtNetLightingAdapter, LightingSceneMapping
            from .playback import (
                GuardedPlaybackOrchestrator,
                RateLimitedPlaybackAdapter,
                SimulatedPlaybackAdapter,
            )
            from .rewards import control_event_payload
            from .room_state import EnvironmentalContext

            if not math.isfinite(args.interval) or not 0.1 <= args.interval <= 3600:
                raise ValueError("control daemon interval must be within 0.1..3600 seconds")
            if not 0 <= args.iterations <= 1_000_000:
                raise ValueError("control daemon iterations must be within 0..1000000")
            if not math.isfinite(args.max_input_age) or not 1 <= args.max_input_age <= 3600:
                raise ValueError("max input age must be within 1..3600 seconds")
            if not math.isfinite(args.playback_command_cooldown) or not 0.1 <= args.playback_command_cooldown <= 3600:
                raise ValueError("playback command cooldown must be within 0.1..3600 seconds")
            if args.virtualdj_mapping and args.mixxx_mapping:
                raise ValueError("configure either VirtualDJ or Mixxx playback control, not both")
            sources = [StaticJSONMetricsSource(path) for path in args.metrics_json]
            if args.mqtt_host or args.mqtt_topic:
                if not args.mqtt_host or not args.mqtt_topic:
                    raise ValueError("MQTT ingestion requires both --mqtt-host and --mqtt-topic")
                from .mqtt_input import MQTTZoneMetricsSource

                sources.append(MQTTZoneMetricsSource(args.mqtt_host, args.mqtt_topic, args.mqtt_port))
            if not sources:
                raise ValueError("control daemon requires at least one zone metrics source")

            if args.virtualdj_mapping:
                from .playback_mapping import MappedVirtualDJAdapter, VirtualDJMappingConfig

                playback_adapter = MappedVirtualDJAdapter(
                    VirtualDJMappingConfig.load(args.virtualdj_mapping), base_url=args.virtualdj_url
                )
            elif args.mixxx_mapping:
                from .mixxx_adapter import MixxxCommandMapping, MixxxOSCAdapter

                playback_adapter = MixxxOSCAdapter(
                    args.mixxx_host,
                    args.mixxx_port,
                    MixxxCommandMapping.load(args.mixxx_mapping),
                )
            else:
                playback_adapter = SimulatedPlaybackAdapter()
            lighting_adapter = None
            if args.lighting_mapping:
                lighting_adapter = ArtNetLightingAdapter(
                    args.lighting_host,
                    args.lighting_port,
                    LightingSceneMapping.model_validate(read_json_bounded(args.lighting_mapping)),
                )
            context = EnvironmentalContext()
            if args.context_json:
                context = EnvironmentalContext.model_validate(read_json_bounded(args.context_json))
            playback_adapter = RateLimitedPlaybackAdapter(playback_adapter, args.playback_command_cooldown)
            orchestrator = GuardedPlaybackOrchestrator(playback_adapter)

            iteration = 0
            while True:
                iteration += 1
                active_sources = []
                source_errors = []
                for path in args.metrics_json:
                    try:
                        age = time.time() - Path(path).stat().st_mtime
                        if age <= args.max_input_age:
                            active_sources.append(StaticJSONMetricsSource(path))
                        else:
                            source_errors.append(f"{path}: metrics input is stale ({age:.1f}s old)")
                    except OSError as exc:
                        source_errors.append(f"{path}: {exc}")
                active_sources.extend(source for source in sources if not isinstance(source, StaticJSONMetricsSource))
                zones, fusion_errors = read_fused_zone_metrics(active_sources)
                source_errors.extend(fusion_errors)
                if not zones:
                    summary = {
                        "iteration": iteration,
                        "status": "skipped",
                        "reason": "no valid zone metrics",
                        "source_errors": source_errors[:8],
                    }
                    store.audit("control-daemon", "control-step-skipped", summary)
                else:
                    result = run_control_step(
                        zones,
                        context,
                        orchestrator,
                        lighting_adapter=lighting_adapter,
                        check_resources=True,
                        safety_interlock=lambda: store.get_node_state(EMERGENCY_STOP_KEY) == "engaged",
                    )
                    event_payload = control_event_payload(result)
                    if source_errors:
                        event_payload["source_errors"] = source_errors[:8]
                    store.record_control_event(event_payload, None)
                    summary = {
                        "iteration": iteration,
                        "status": "completed",
                        "zones": len(zones),
                        "action": result["decision"]["action"],
                        "emergency_stop": result["emergency_stop"],
                        "playback_adapter": result["playback_result"]["adapter"],
                        "playback_applied": result["playback_result"]["applied"],
                        "lighting_applied": None if result["lighting_result"] is None else result["lighting_result"]["applied"],
                        "source_error_count": len(source_errors),
                    }
                    store.audit("control-daemon", "control-step-completed", summary)
                print(json.dumps(summary, sort_keys=True), flush=True)
                if args.iterations and iteration >= args.iterations:
                    break
                time.sleep(args.interval)
        elif args.command == "process-queue":
            from .publication import process_publication_queue

            print(json.dumps(process_publication_queue(
                store,
                args.bundle_parent,
                make_torrents=args.torrents,
                torrent_parent=args.torrent_parent,
                include_failed=args.include_failed,
                max_disk_bytes=config.resource_budgets.max_disk_mib * 1024 * 1024,
            ), indent=2))
        elif args.command == "audit":
            print(json.dumps(store.audit_entries(), indent=2))
        elif args.command == "serve-mcp":
            from .mcp_server import serve_stdio

            serve_stdio(RoomPulseAgentService(store, default_scope=args.agent_scope or config.agent_plugin.default_scope))
        elif args.command == "serve-api":
            import uvicorn

            from .api import create_app

            host = args.host or config.api.host
            port = args.port or config.api.port
            token = read_operator_token(args.operator_token_file or config.api.operator_token_file)
            loopback = _loopback_host(host)
            allow_insecure_loopback = args.allow_unauthenticated_loopback or config.api.allow_unauthenticated_loopback
            if token is None and not loopback:
                raise ValueError("non-loopback API binding requires an operator token file or ROOMPULSE_OPERATOR_TOKEN")
            if token is None and loopback and not allow_insecure_loopback:
                raise ValueError("loopback API requires an operator token unless --allow-unauthenticated-loopback is explicit")
            certfile = args.tls_certfile or (str(config.api.tls_certfile) if config.api.tls_certfile else None)
            keyfile = args.tls_keyfile or (str(config.api.tls_keyfile) if config.api.tls_keyfile else None)
            if bool(certfile) != bool(keyfile):
                raise ValueError("TLS requires both certificate and key files")
            if keyfile and Path(keyfile).stat().st_mode & 0o077:
                raise ValueError("TLS private key file must not be readable by group/others")
            if not loopback and not certfile:
                raise ValueError("non-loopback API binding requires TLS certificate and key files")
            uvicorn.run(
                create_app(
                    store,
                    operator_token=token,
                    max_body_bytes=config.api.max_body_bytes,
                    rate_limit_per_minute=config.api.rate_limit_per_minute,
                    control_rate_limit_per_minute=config.api.control_rate_limit_per_minute,
                ),
                host=host,
                port=port,
                log_level="warning",
                ssl_certfile=certfile,
                ssl_keyfile=keyfile,
            )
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
