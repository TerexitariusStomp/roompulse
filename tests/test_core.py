from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from roompulse_core.agent import AgentPermissionError, RoomPulseAgentService
from roompulse_core.artifacts import ArtifactContent, SignedArtifact
from roompulse_core.bundles import copy_bundle, read_bundle, write_bundle
from roompulse_core.crypto import generate_keypair, public_key_from_secret, sign_content
from roompulse_core.federation import ingest_artifact_bytes, publish_local_artifact
from roompulse_core.privacy import PrivacyGateError, enforce_public_privacy
from roompulse_core.store import NodeStore


def make_artifact(secret: str, payload: dict | None = None) -> SignedArtifact:
    content = ArtifactContent(
        artifact_type="evidence_bundle",
        created_bucket="2026-01-02T03",
        publisher_pubkey=public_key_from_secret(secret),
        license="AGPL-3.0-or-later",
        payload=payload or {"summary": "aggregate-only", "zones": {"floor": {"score": 0.7}}},
    )
    return SignedArtifact.from_content(content, [sign_content(content, secret)])


def test_sign_verify_and_tamper_detection():
    secret, _ = generate_keypair()
    artifact = make_artifact(secret)
    assert artifact.artifact_id == artifact.content.artifact_id()

    tampered_payload = dict(artifact.content.payload)
    tampered_payload["summary"] = "changed"
    tampered_content = artifact.content.model_copy(update={"payload": tampered_payload})
    from roompulse_core.crypto import verify_content_signature

    assert not verify_content_signature(tampered_content, artifact.signatures[0])


@pytest.mark.parametrize(
    "payload",
    [
        {"face_embedding": [1, 2, 3]},
        {"note": "event at 2026-01-02T03:04:05Z"},
        {"file": "clip.mp4"},
        {"device": "aa:bb:cc:dd:ee:ff"},
        {"endpoint": "192.168.1.20"},
        {"payload_type": "application/x-executable"},
        {"opaque": "x" * 5000},
    ],
)
def test_privacy_gate_blocks_obvious_private_or_executable_content(payload):
    secret, _ = generate_keypair()
    artifact = make_artifact(secret, payload)
    with pytest.raises(PrivacyGateError):
        enforce_public_privacy(artifact.content)


def test_publish_queue_search_and_audit(tmp_path):
    secret, public = generate_keypair()
    store = NodeStore(tmp_path / "node.sqlite3")
    artifact = make_artifact(secret)
    result = publish_local_artifact(artifact, store)
    assert result.status == "queued"
    assert store.artifact_status(artifact.artifact_id) == "validated"
    assert store.queue_entries()[0]["artifact_id"] == artifact.artifact_id
    rows = store.search("aggregate-only")
    assert rows and rows[0]["publisher_pubkey"] == public
    audit = store.audit_entries()
    assert audit[0]["action"] == "artifact-publication-queued"
    assert audit[0]["entry_hash"] != audit[0]["prev_hash"]
    store.close()


def test_manual_two_node_export_import_trusted_and_untrusted(tmp_path):
    secret, public = generate_keypair()
    artifact = make_artifact(secret)
    source = NodeStore(tmp_path / "source.sqlite3")
    publish_local_artifact(artifact, source)
    bundle = write_bundle(artifact, tmp_path / "bundle")
    assert read_bundle(bundle).artifact_id == artifact.artifact_id

    untrusted = NodeStore(tmp_path / "untrusted.sqlite3")
    result = ingest_artifact_bytes(artifact.to_json_bytes(), untrusted, set())
    assert result.status == "quarantined"

    trusted = NodeStore(tmp_path / "trusted.sqlite3")
    result = ingest_artifact_bytes(artifact.to_json_bytes(), trusted, {public})
    assert result.status == "validated"
    assert trusted.get_artifact(artifact.artifact_id) is not None


def test_agent_scopes_proposals_and_audit(tmp_path):
    secret, _ = generate_keypair()
    store = NodeStore(tmp_path / "node.sqlite3")
    artifact = make_artifact(secret)
    service = RoomPulseAgentService(store)

    with pytest.raises(AgentPermissionError):
        service.submit_artifact_proposal(
            artifact.to_json_bytes().decode(), agent_id="public-agent", scope="public-read"
        )

    result = service.submit_artifact_proposal(
        artifact.to_json_bytes().decode(), agent_id="contributor-agent", scope="contributor"
    )
    assert result["status"] == "agent-proposal"
    assert result["publication"] == "not-queued"
    assert store.queue_entries() == []

    found = service.search_public_catalog("aggregate-only", agent_id="public-agent")
    assert found["results"][0]["artifact_id"] == artifact.artifact_id
    preview = service.publication_privacy_preview(
        artifact.artifact_id, scope="contributor", agent_id="contributor-agent"
    )
    assert preview["publishable"] is True
    actions = [row["action"] for row in store.audit_entries()]
    assert "agent-submit-artifact-proposal" in actions
    assert "agent-search-catalog" in actions


def test_bundle_corruption_rejected(tmp_path):
    secret, _ = generate_keypair()
    artifact = make_artifact(secret)
    bundle = write_bundle(artifact, tmp_path / "bundle")
    path = bundle / "artifact.json"
    data = json.loads(path.read_text())
    data["content"]["payload"]["summary"] = "corrupted"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_bundle(bundle)


def test_room_state_heaving_and_policy_intensification():
    from roompulse_core.policy import PolicyAction, RuleBasedDJPolicy
    from roompulse_core.room_state import (
        EnvironmentalContext,
        ZoneMetrics,
        ZoneRole,
        estimate_room_state,
    )

    zones = [
        ZoneMetrics(
            zone_id="floor",
            role=ZoneRole.DANCEFLOOR,
            occupancy=45,
            active_ratio=0.72,
            motion_energy=0.76,
            beat_alignment=0.82,
            phase_coherence=0.74,
            density=0.42,
            turbulence=0.12,
            entries=5,
            exits=1,
            camera_confidence=0.9,
        )
    ]
    state = estimate_room_state(zones, EnvironmentalContext(track_section="buildup"))
    assert state.classification.value == "heaving"
    decision = RuleBasedDJPolicy().decide(state, EnvironmentalContext(track_section="buildup"))
    assert decision.action == PolicyAction.MAINTAIN_PEAK
    assert decision.intensity_delta == 0


def test_safety_overrides_engagement_and_blocks_execution():
    from roompulse_core.playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
    from roompulse_core.policy import PolicyAction, RuleBasedDJPolicy
    from roompulse_core.room_state import (
        EnvironmentalContext,
        ZoneMetrics,
        ZoneRole,
        estimate_room_state,
    )

    zone = ZoneMetrics(
        zone_id="floor",
        role=ZoneRole.DANCEFLOOR,
        occupancy=80,
        active_ratio=0.9,
        motion_energy=0.9,
        beat_alignment=0.9,
        phase_coherence=0.9,
        density=0.95,
        turbulence=0.8,
        camera_confidence=0.95,
    )
    state = estimate_room_state([zone], EnvironmentalContext(track_section="drop"))
    decision = RuleBasedDJPolicy().decide(state, EnvironmentalContext(track_section="drop"))
    assert decision.action == PolicyAction.SAFETY_HOLD
    assert decision.suppress_intensification is True
    adapter = SimulatedPlaybackAdapter()
    result = GuardedPlaybackOrchestrator(adapter).apply(decision)
    assert result.applied is False
    assert adapter.intents == []


def test_drifting_room_requires_human_and_multi_causal_rationale():
    from roompulse_core.policy import PolicyAction, RuleBasedDJPolicy
    from roompulse_core.room_state import (
        EnvironmentalContext,
        ZoneMetrics,
        ZoneRole,
        estimate_room_state,
    )

    zone = ZoneMetrics(
        zone_id="floor",
        role=ZoneRole.DANCEFLOOR,
        occupancy=30,
        active_ratio=0.2,
        motion_energy=0.3,
        beat_alignment=0.25,
        phase_coherence=0.2,
        density=0.2,
        turbulence=0.1,
        entries=0,
        exits=5,
        camera_confidence=0.9,
    )
    state = estimate_room_state([zone], EnvironmentalContext())
    decision = RuleBasedDJPolicy().decide(state, EnvironmentalContext())
    assert state.classification.value == "drifting"
    assert decision.action == PolicyAction.REDUCE_OR_CHANGE_CHANNEL
    assert decision.requires_human_confirmation is True
    assert "fatigue" in decision.rationale


def test_resource_governor_modes():
    from roompulse_core.resource import ResourceGovernor, ResourceMode, ResourceSnapshot

    governor = ResourceGovernor()
    normal = governor.decide(ResourceSnapshot(load_per_cpu=0.2, memory_used_ratio=0.4, cpu_count=8))
    degraded = governor.decide(ResourceSnapshot(load_per_cpu=0.75, memory_used_ratio=0.4, cpu_count=8))
    critical = governor.decide(ResourceSnapshot(load_per_cpu=1.1, memory_used_ratio=0.4, cpu_count=8))
    assert normal.mode == ResourceMode.NORMAL
    assert degraded.pause_seeding is True
    assert critical.mode == ResourceMode.CRITICAL
    assert critical.perception_fps_scale < degraded.perception_fps_scale


def test_simulated_control_step_applies_safe_intensification():
    from roompulse_core.control_loop import run_control_step
    from roompulse_core.playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
    from roompulse_core.room_state import EnvironmentalContext, ZoneMetrics, ZoneRole

    adapter = SimulatedPlaybackAdapter()
    zone = ZoneMetrics(
        zone_id="floor",
        role=ZoneRole.DANCEFLOOR,
        occupancy=25,
        active_ratio=0.58,
        motion_energy=0.62,
        beat_alignment=0.66,
        phase_coherence=0.58,
        density=0.3,
        turbulence=0.1,
        camera_confidence=0.9,
    )
    result = run_control_step(
        [zone],
        EnvironmentalContext(track_section="buildup"),
        GuardedPlaybackOrchestrator(adapter),
        check_resources=False,
    )
    assert result["decision"]["action"] in {"intensify-after-section", "maintain-peak"}
    assert result["playback_result"]["applied"] is True
    assert len(adapter.intents) == 1


def test_optional_mcp_adapter_constructs_tools():
    pytest.importorskip("mcp")
    import asyncio

    from roompulse_core.mcp_server import create_mcp_server

    store = NodeStore("/tmp/roompulse-mcp-test.sqlite3")
    try:
        server = create_mcp_server(RoomPulseAgentService(store))

        async def list_names():
            return sorted(tool.name for tool in await server.list_tools())

        assert "search_public_catalog" in asyncio.run(list_names())
    finally:
        store.close()


def test_robust_federated_median_limits_outlier_influence():
    from roompulse_core.federated import aggregate_model_artifacts

    secret_a, _ = generate_keypair()
    secret_b, _ = generate_keypair()
    secret_bad, _ = generate_keypair()

    def model_artifact(secret, value):
        content = ArtifactContent(
            artifact_type="model_update",
            created_bucket="2026-01-02T03",
            publisher_pubkey=public_key_from_secret(secret),
            license="AGPL-3.0-or-later",
            payload={"parameters": {"weights": [value, 0.2]}},
        )
        return SignedArtifact.from_content(content, [sign_content(content, secret)])

    result = aggregate_model_artifacts(
        [model_artifact(secret_a, 0.4), model_artifact(secret_b, 0.5), model_artifact(secret_bad, 99.0)]
    )
    assert result["input_updates"] == 3
    assert result["parameters"]["weights"][0] == 0.5


def test_static_json_input_normalizes_vendor_spellings_and_rejects_identity(tmp_path):
    from roompulse_core.inputs import StaticJSONMetricsSource, normalize_zone_metrics

    path = tmp_path / "zones.json"
    path.write_text(json.dumps({"zones": [{
        "zone": "main-floor",
        "people": 12,
        "participation": 0.5,
        "motion": 0.6,
        "beat_sync": 0.7,
        "synchrony": 0.55,
        "crowd_density": 0.3,
        "confidence": 0.8,
    }]}))
    zones = StaticJSONMetricsSource(path).read_zone_metrics()
    assert zones[0].zone_id == "main-floor"
    assert zones[0].role.value == "dancefloor"
    assert zones[0].beat_alignment == 0.7
    with pytest.raises(ValueError):
        normalize_zone_metrics({"zone": "x", "face_embedding": [1]})


def test_delayed_reward_and_control_event_history(tmp_path):
    from roompulse_core.control_loop import run_control_step
    from roompulse_core.playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
    from roompulse_core.rewards import compute_delayed_reward, control_event_payload
    from roompulse_core.room_state import EnvironmentalContext, RoomState, ZoneMetrics, ZoneRole

    before_zone = ZoneMetrics(
        zone_id="floor", role=ZoneRole.DANCEFLOOR, occupancy=20, active_ratio=0.4,
        motion_energy=0.4, beat_alignment=0.4, phase_coherence=0.4, density=0.2,
        turbulence=0.1, camera_confidence=0.9,
    )
    result = run_control_step(
        [before_zone], EnvironmentalContext(track_section="buildup"),
        GuardedPlaybackOrchestrator(SimulatedPlaybackAdapter()), check_resources=False,
    )
    before = RoomState.model_validate(result["room_state"])
    after = before.model_copy(update={
        "engagement_score": min(1, before.engagement_score + 0.2),
        "participation_ratio": min(1, before.participation_ratio + 0.1),
    })
    from roompulse_core.policy import PolicyDecision
    reward = compute_delayed_reward(before, after, PolicyDecision.model_validate(result["decision"]))
    assert reward > 0
    store = NodeStore(tmp_path / "history.sqlite3")
    event_id = store.record_control_event(control_event_payload(result, reward), reward)
    assert event_id == 1
    assert store.control_events()[0]["reward"] == pytest.approx(reward)
    store.close()


def test_oversized_ingest_rejected(tmp_path):
    store = NodeStore(tmp_path / "node.sqlite3")
    with pytest.raises(ValueError, match="1 MiB"):
        ingest_artifact_bytes(b"x" * (1_048_577), store, set())
    store.close()


def test_opencv_motion_analyzer_detects_synthetic_motion():
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from roompulse_core.perception import OpticalMotionAnalyzer, RectZone

    analyzer = OpticalMotionAnalyzer()
    zone = RectZone(zone_id="floor", x=0.0, y=0.0, width=1.0, height=1.0)
    frame1 = np.zeros((80, 80, 3), dtype=np.uint8)
    frame2 = frame1.copy()
    frame2[20:40, 20:40] = 255
    assert analyzer.process_frame(frame1, [zone], at=1.0) == []
    readings = analyzer.process_frame(frame2, [zone], at=1.1)
    assert readings[0].motion_energy > 0
    assert readings[0].active_ratio > 0
    metrics = analyzer.to_zone_metrics(readings, [zone], bpm=120)
    assert metrics[0].camera_confidence < 0.5


def test_operator_api_health_and_catalog(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    secret, _ = generate_keypair()
    store = NodeStore(tmp_path / "api.sqlite3")
    artifact = make_artifact(secret)
    publish_local_artifact(artifact, store)
    client = TestClient(create_app(store))
    assert client.get("/health").json()["strict_serverless"] is True
    results = client.get("/catalog").json()["results"]
    assert results[0]["artifact_id"] == artifact.artifact_id
    assert client.get("/queue").json()["results"][0]["artifact_id"] == artifact.artifact_id
    store.close()


def test_libtorrent_torrent_creation_and_seed_daemon_status(tmp_path):
    pytest.importorskip("libtorrent")
    from roompulse_core.torrenting import LibtorrentBackend, LibtorrentSeedDaemon

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "artifact.json").write_text("{}")
    torrent = LibtorrentBackend().create_torrent_file(bundle, tmp_path / "bundle.torrent")
    assert torrent.exists() and torrent.stat().st_size > 0
    daemon = LibtorrentSeedDaemon(listen_port=0)
    try:
        daemon.seed_bundle(bundle, torrent)
        status = daemon.status()
        assert status[0]["name"] == "bundle"
    finally:
        daemon.stop()


def test_direct_trackerless_torrent_transfer_between_local_sessions(tmp_path):
    pytest.importorskip("libtorrent")
    from roompulse_core.torrenting import LibtorrentBackend, download_torrent_direct

    bundle = tmp_path / "src" / "bundle"
    bundle.mkdir(parents=True)
    (bundle / "artifact.json").write_text('{"ok":true}')
    torrent = LibtorrentBackend().create_torrent_file(bundle, tmp_path / "bundle.torrent")

    import libtorrent as lt
    seed_session = lt.session({"listen_interfaces":"127.0.0.1:41011","enable_dht":False,"enable_lsd":False,"enable_upnp":False,"enable_natpmp":False})
    params = lt.add_torrent_params()
    params.ti = lt.torrent_info(str(torrent))
    params.save_path = str(bundle.parent)
    params.flags |= lt.torrent_flags.seed_mode
    seed_session.add_torrent(params)

    dest = tmp_path / "download"
    dest.mkdir()
    download_torrent_direct(torrent, dest, peer=("127.0.0.1", 41011), listen_port=41012, timeout=5)
    assert (dest / "bundle" / "artifact.json").read_text() == '{"ok":true}'
    del seed_session


def test_operator_api_control_step_is_simulated_and_recorded(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    store = NodeStore(tmp_path / "api-control.sqlite3")
    client = TestClient(create_app(store))
    payload = {
        "zones": [{
            "zone_id":"floor","role":"dancefloor","occupancy":20,"active_ratio":0.55,
            "motion_energy":0.6,"beat_alignment":0.65,"phase_coherence":0.55,
            "density":0.2,"turbulence":0.1,"camera_confidence":0.9
        }],
        "context":{"track_section":"buildup"},
    }
    response = client.post("/control-step", json=payload)
    assert response.status_code == 200
    assert response.json()["playback_result"]["adapter"] == "simulated-playback"
    assert client.get("/control-events").json()["results"]
    store.close()


def test_catalog_snapshot_contains_public_metadata_only(tmp_path):
    from roompulse_core.catalog import create_catalog_snapshot

    secret, _ = generate_keypair()
    store = NodeStore(tmp_path / "catalog.sqlite3")
    artifact = make_artifact(secret)
    publish_local_artifact(artifact, store)
    snapshot = create_catalog_snapshot(store, secret)
    entries = snapshot.content.payload["entries"]
    assert any(row["artifact_id"] == artifact.artifact_id for row in entries)
    assert "payload" not in entries[0]
    store.close()


def test_trust_quorum_controls_model_adoption(tmp_path):
    from roompulse_core.artifacts import ProvenanceMetadata
    from roompulse_core.trust import TrustPolicy, evaluate_model_artifact

    model_secret, model_pub = generate_keypair()
    val_secret, val_pub = generate_keypair()
    model_content = ArtifactContent(
        artifact_type="model_update", created_bucket="2026-01-02T03", publisher_pubkey=model_pub,
        license="AGPL-3.0-or-later", payload={"parameters":{"w":[0.1]}},
    )
    model = SignedArtifact.from_content(model_content, [sign_content(model_content, model_secret)])
    att_content = ArtifactContent(
        artifact_type="validation_attestation", created_bucket="2026-01-02T03", publisher_pubkey=val_pub,
        license="AGPL-3.0-or-later", payload={"result":"pass"},
        provenance=ProvenanceMetadata(source_artifact_ids=[model.artifact_id]),
    )
    att = SignedArtifact.from_content(att_content, [sign_content(att_content, val_secret)])
    policy = TrustPolicy(accepted_publishers={model_pub}, accepted_validators={val_pub}, validator_quorum=1)
    assert evaluate_model_artifact(model, [att], policy).adopt is True
    assert evaluate_model_artifact(model, [], policy).adopt is False


def test_validation_and_rollback_artifact_helpers():
    from roompulse_core.rollback import create_rollback
    from roompulse_core.validation import create_validation_attestation
    secret, _ = generate_keypair()
    target = make_artifact(secret)
    att = create_validation_attestation(secret, target.artifact_id, "pass", {"score": 0.9})
    rb = create_rollback(secret, target.artifact_id, None, "failed validation")
    assert att.content.artifact_type == "validation_attestation"
    assert target.artifact_id in att.content.provenance.source_artifact_ids
    assert rb.content.artifact_type == "revocation"
    assert rb.content.payload["revoked_artifact_id"] == target.artifact_id


def test_safetensors_roundtrip():
    pytest.importorskip("safetensors")
    from roompulse_core.model_payloads import decode_safetensors_tensors, encode_safetensors_tensors
    encoded = encode_safetensors_tensors({"w": [0.1, 0.2]})
    assert decode_safetensors_tensors(encoded)["w"] == pytest.approx([0.1, 0.2])


def test_virtualdj_mapping_requires_explicit_commands():
    from roompulse_core.playback_mapping import MappedVirtualDJAdapter, VirtualDJMappingConfig
    from roompulse_core.policy import PolicyAction, PolicyDecision
    adapter = MappedVirtualDJAdapter(VirtualDJMappingConfig())
    decision = PolicyDecision(action=PolicyAction.MAINTAIN, intensity_delta=0, suppress_intensification=False, requires_human_confirmation=False, transition_timing="next", rationale="test", confidence=1)
    assert adapter.apply_intent(decision).applied is False


def test_mixxx_adapter_requires_explicit_mapping(monkeypatch):
    from roompulse_core.mixxx_adapter import MixxxOSCAdapter
    from roompulse_core.policy import PolicyAction, PolicyDecision
    adapter = MixxxOSCAdapter()
    decision = PolicyDecision(action=PolicyAction.MAINTAIN, intensity_delta=0, suppress_intensification=False, requires_human_confirmation=False, transition_timing="next", rationale="test", confidence=1)
    assert adapter.apply_intent(decision).applied is False


def test_mixxx_osc_message_encoding_is_binary_osc():
    from roompulse_core.mixxx_adapter import encode_osc_message

    assert encode_osc_message("/[Channel1]/play") == (
        b"/[Channel1]/play" + b"\0" * 4 + b",\0\0\0"
    )
    assert encode_osc_message("/[Channel1]/volume", [0.5]) == (
        b"/[Channel1]/volume" + b"\0" * 2 + b",f\0\0" + b"\x3f\x00\x00\x00"
    )


def test_mixxx_adapter_maps_bounded_strong_intensity_deltas(monkeypatch):
    from roompulse_core.mixxx_adapter import MixxxCommandMapping, MixxxOSCAdapter
    from roompulse_core.policy import PolicyAction, PolicyDecision

    mapping = MixxxCommandMapping(
        intensify_command="/[Channel1]/volume_up",
        reduce_command="/[Channel1]/volume_down",
        maintain_command="/[Channel1]/noop",
        dry_run=False,
        max_abs_intensity_delta=2,
    )
    adapter = MixxxOSCAdapter(mapping=mapping)
    sent = []
    monkeypatch.setattr(adapter, "send", sent.append)

    def decision(delta):
        return PolicyDecision(action=PolicyAction.MAINTAIN, intensity_delta=delta, suppress_intensification=False, requires_human_confirmation=False, transition_timing="next", rationale="test", confidence=1)

    assert adapter.apply_intent(decision(2)).applied is True
    assert adapter.apply_intent(decision(-2)).applied is True
    assert sent == ["/[Channel1]/volume_up", "/[Channel1]/volume_down"]


def test_secure_aggregation_threshold_share_roundtrip_and_quorum_failure():
    from roompulse_core.secure_aggregation import (
        SecureAggregationError,
        combine_secure_shares,
        split_numeric_parameters,
    )

    parameters = {"weights": [0.1, -0.25, 2.5], "bias": [0.01]}
    material = split_numeric_parameters(parameters, threshold=2, share_count=3)
    assert material["scheme"] == "roompulse.shamir-fixedpoint.v1"
    combined = combine_secure_shares(material["shares"][:2], threshold=2)
    assert combined["weights"] == pytest.approx(parameters["weights"], abs=1e-6)
    assert combined["bias"] == pytest.approx(parameters["bias"], abs=1e-6)
    with pytest.raises(SecureAggregationError):
        combine_secure_shares(material["shares"][:1], threshold=2)


def test_trust_policy_enforces_age_and_trusted_revocation():
    from datetime import UTC, datetime

    from roompulse_core.rollback import create_rollback
    from roompulse_core.trust import TrustPolicy, evaluate_model_artifact
    from roompulse_core.validation import create_validation_attestation

    model_secret, model_pub = generate_keypair()
    val_secret, val_pub = generate_keypair()
    content = ArtifactContent(
        artifact_type="model_update", created_bucket="2026-01-02T03", publisher_pubkey=model_pub,
        license="AGPL-3.0-or-later", payload={"parameters":{"w":[0.1]}},
    )
    model = SignedArtifact.from_content(content, [sign_content(content, model_secret)])
    att = create_validation_attestation(val_secret, model.artifact_id, "pass")
    policy = TrustPolicy(
        accepted_publishers={model_pub}, accepted_validators={val_pub}, validator_quorum=1,
        max_artifact_age_hours=2,
    )
    now = datetime(2026, 1, 2, 4, 30, tzinfo=UTC)
    assert evaluate_model_artifact(model, [att], policy, now=now).adopt is True
    stale_now = datetime(2026, 1, 2, 6, 1, tzinfo=UTC)
    assert "age" in evaluate_model_artifact(model, [att], policy, now=stale_now).reason
    rollback = create_rollback(model_secret, model.artifact_id, None, "bad validation")
    decision = evaluate_model_artifact(model, [att], policy, [rollback], now)
    assert decision.adopt is False
    assert "revoked" in decision.reason


def test_ingested_revocation_marks_existing_target_revoked(tmp_path):
    from roompulse_core.rollback import create_rollback

    secret, public = generate_keypair()
    store = NodeStore(tmp_path / "node.sqlite3")
    target = make_artifact(secret)
    publish_local_artifact(target, store)
    rollback = create_rollback(secret, target.artifact_id, None, "operator rollback")
    result = ingest_artifact_bytes(rollback.to_json_bytes(), store, {public})
    assert result.status == "validated"
    assert store.artifact_status(target.artifact_id) == "revoked"
    store.close()


def test_replay_validation_attestation_uses_only_aggregate_metrics():
    from roompulse_core.validation import (
        create_replay_validation_attestation,
        replay_control_event_metrics,
    )

    secret, _ = generate_keypair()
    events = [
        {"reward": 0.2, "event_json": '{"decision":{"action":"maintain"}}'},
        {"reward": 0.1, "event_json": '{"decision":{"action":"maintain"}}'},
        {"reward": -0.05, "event_json": '{"decision":{"action":"reduce-or-change-channel"}}'},
    ]
    metrics = replay_control_event_metrics(events)
    assert metrics["event_count"] == 3
    assert metrics["actions"]["maintain"] == 2
    att = create_replay_validation_attestation(secret, "target", events, min_events=3)
    assert att.content.payload["result"] == "pass"
    assert "event_json" not in json.dumps(att.content.payload)


def test_secure_share_artifacts_reconstruct_model_parameters():
    from roompulse_core.secure_aggregation import (
        combine_secure_model_share_artifacts,
        create_secure_model_share_artifacts,
    )

    secret, _ = generate_keypair()
    artifacts = create_secure_model_share_artifacts(secret, {"w": [0.3, -0.2]}, 2, 3)
    assert len(artifacts) == 3
    result = combine_secure_model_share_artifacts(artifacts[:2])
    assert result["input_shares"] == 2
    assert result["parameters"]["w"] == pytest.approx([0.3, -0.2], abs=1e-6)


def test_frigate_aggregator_counts_active_people_without_propagating_ids():
    from roompulse_core.camera_adapters import FrigateEventAggregator

    aggregator = FrigateEventAggregator(window_seconds=30)
    aggregator.process_event({"type":"new", "after":{"id":"track-a", "label":"person", "current_zones":["floor"], "entered_zones":["floor"], "score":0.8}}, at=10)
    aggregator.process_event({"type":"update", "after":{"id":"track-b", "label":"person", "current_zones":["floor"], "score":0.9}}, at=11)
    metrics = aggregator.read_zone_metrics(at=12)
    assert metrics[0].occupancy == 2
    assert metrics[0].entries == 1
    aggregator.process_event({"type":"end", "after":{"id":"track-a", "label":"person", "current_zones":["floor"], "score":0.8}}, at=13)
    metrics = aggregator.read_zone_metrics(at=14)
    assert metrics[0].occupancy == 1
    assert metrics[0].exits == 1
    assert "track-a" not in json.dumps([m.model_dump(mode="json") for m in metrics])


def test_modelpipe_frame_normalizes_absolute_boxes_to_zones():
    from roompulse_core.camera_adapters import normalize_modelpipe_frame
    from roompulse_core.perception import RectZone

    zones = [RectZone(zone_id="floor", x=0.0, y=0.0, width=0.5, height=1.0)]
    frame = {
        "width": 100, "height": 100, "motion_energy": 0.4,
        "detections": [
            {"label":"person", "confidence":0.9, "bbox":[10, 20, 20, 40], "track_id":"local"},
            {"label":"person", "confidence":0.8, "bbox":[70, 20, 20, 40], "track_id":"other"},
        ],
    }
    metrics = normalize_modelpipe_frame(frame, zones, max_occupancy_per_zone=10)
    assert metrics[0].occupancy == 1
    assert metrics[0].motion_energy == pytest.approx(0.4)
    assert "track_id" not in json.dumps(metrics[0].model_dump(mode="json"))


def test_onvif_event_xml_parses_people_count_and_motion():
    from roompulse_core.camera_adapters import parse_onvif_event_xml

    xml = '''<tev:PullMessagesResponse xmlns:tev="http://www.onvif.org/ver10/events/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
      <tev:NotificationMessage><tt:Message>
        <tt:Source><tt:SimpleItem Name="VideoSourceToken" Value="cam1"/></tt:Source>
        <tt:Data>
          <tt:SimpleItem Name="PeopleCount" Value="7"/>
          <tt:SimpleItem Name="Motion" Value="true"/>
        </tt:Data>
      </tt:Message></tev:NotificationMessage>
    </tev:PullMessagesResponse>'''
    metrics = parse_onvif_event_xml(xml, {"cam1":"floor"})
    assert metrics[0].zone_id == "floor"
    assert metrics[0].occupancy == 7
    assert metrics[0].motion_energy == 1


def test_wifi_sensing_rejects_device_identifiers_and_normalizes_aggregate(tmp_path):
    from roompulse_core.wifi_sensing import WiFiSensingJSONSource, normalize_wifi_sensing

    with pytest.raises(ValueError):
        normalize_wifi_sensing({"zone":"floor", "mac_address":"aa:bb"})
    metric = normalize_wifi_sensing({"zone":"floor", "presence_count":4, "doppler_energy":0.5, "confidence":0.8})
    assert metric.occupancy == 4
    assert metric.camera_confidence <= 0.65
    path = tmp_path / "wifi.jsonl"
    path.write_text('{"zone":"floor","presence_count":3,"doppler_energy":0.4}\n')
    assert WiFiSensingJSONSource(path).read_zone_metrics()[0].occupancy == 3


def test_catalog_head_payload_target_and_privacy_budget():
    from roompulse_core.catalog_head import (
        CatalogHeadError,
        build_catalog_head_payload,
        catalog_head_target_id,
        ed25519_bep44_key_bytes,
    )

    secret, public = generate_keypair()
    private_key, public_key = ed25519_bep44_key_bytes(secret)
    assert len(private_key) == 64
    assert len(public_key) == 32
    assert catalog_head_target_id(public) == catalog_head_target_id(public)
    artifact_id = make_artifact(secret).artifact_id
    payload = build_catalog_head_payload(artifact_id, "a" * 40, 7)
    assert payload["schema"] == "roompulse.catalog-head.v1"
    with pytest.raises(CatalogHeadError):
        build_catalog_head_payload(artifact_id, peer_hints=[{"endpoint":"192.168.1.20:6881"}])


def test_catalog_head_publish_call_accepts_roompulse_ed25519_key():
    pytest.importorskip("libtorrent")
    from roompulse_core.catalog_head import DHTCatalogHeadClient, build_catalog_head_payload

    secret, _ = generate_keypair()
    client = DHTCatalogHeadClient()
    try:
        target = client.publish(secret, build_catalog_head_payload(make_artifact(secret).artifact_id))
        assert len(target) == 40
    finally:
        del client.session


def test_persistent_seed_daemon_restores_manifest_and_applies_resource_pause(tmp_path):
    pytest.importorskip("libtorrent")
    from roompulse_core.resource import ResourceDecision, ResourceMode
    from roompulse_core.torrenting import LibtorrentSeedDaemon

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "artifact.json").write_text("{}")
    state = tmp_path / "seed-state"
    cache = tmp_path / "peers.json"
    daemon = LibtorrentSeedDaemon(listen_port=0, peer_cache_path=cache, state_dir=state)
    try:
        torrent = tmp_path / "bundle.torrent"
        daemon.seed_bundle(bundle, torrent)
        assert (state / "seeds.json").exists()
        decision = ResourceDecision(mode=ResourceMode.DEGRADED, perception_fps_scale=0.5, pause_seeding=True, defer_training=True, rationale="test")
        assert daemon.apply_resource_decision(decision)["seeding_paused"] is True
        daemon.refresh_peer_cache()
    finally:
        daemon.stop()

    restored = LibtorrentSeedDaemon(listen_port=0, peer_cache_path=cache, state_dir=state)
    try:
        assert restored.restore_persistent_seeds() == 1
        assert restored.status()[0]["name"] == "bundle"
    finally:
        restored.stop()


def test_semantic_mixxx_mapping_defaults_to_dry_run_and_enforces_allowlist():
    from roompulse_core.mixxx_adapter import MixxxCommandMapping, MixxxOSCAdapter
    from roompulse_core.policy import PolicyAction, PolicyDecision

    decision = PolicyDecision(action=PolicyAction.INTENSIFY_AFTER_SECTION, intensity_delta=1, suppress_intensification=False, requires_human_confirmation=False, transition_timing="post-drop-or-next-phrase", rationale="test", confidence=1)
    mapping = MixxxCommandMapping(
        intensify_command="/[Channel1]/volume_up",
        command_allow_prefixes=["/[Channel1]/"],
        require_known_transition_timing=True,
        allowed_transition_timings=["post-drop-or-next-phrase"],
    )
    adapter = MixxxOSCAdapter(mapping=mapping)
    result = adapter.apply_intent(decision)
    assert result.applied is False
    assert "dry_run" in result.detail
    bad = MixxxOSCAdapter(mapping=mapping.model_copy(update={"command_allow_prefixes":["/[Channel2]/"]}))
    rejected = bad.apply_intent(decision)
    assert "allow prefixes" in rejected.detail


def test_semantic_mixxx_mapping_blocks_human_confirmation_even_without_orchestrator():
    from roompulse_core.mixxx_adapter import MixxxCommandMapping, MixxxOSCAdapter
    from roompulse_core.policy import PolicyAction, PolicyDecision

    mapping = MixxxCommandMapping(reduce_command="/[Channel1]/volume_down", dry_run=False)
    adapter = MixxxOSCAdapter(mapping=mapping)
    decision = PolicyDecision(action=PolicyAction.REDUCE_OR_CHANGE_CHANNEL, intensity_delta=-1, suppress_intensification=True, requires_human_confirmation=True, transition_timing="next-section-boundary", rationale="test", confidence=1)
    assert "human confirmation" in adapter.apply_intent(decision).detail


def test_semantic_virtualdj_mapping_validation_dry_run_and_execution(monkeypatch):
    from roompulse_core.playback_mapping import MappedVirtualDJAdapter, VirtualDJMappingConfig
    from roompulse_core.policy import PolicyAction, PolicyDecision

    decision = PolicyDecision(action=PolicyAction.INTENSIFY_AFTER_SECTION, intensity_delta=1, suppress_intensification=False, requires_human_confirmation=False, transition_timing="next-phrase", rationale="test", confidence=1)
    mapping = VirtualDJMappingConfig(
        intensify_command="deck master effect_active 'energy' on",
        require_known_transition_timing=True,
        allowed_transition_timings=["next-phrase"],
        command_allow_prefixes=["deck master"],
    )
    adapter = MappedVirtualDJAdapter(mapping)
    dry = adapter.apply_intent(decision)
    assert dry.applied is False
    assert "dry_run" in dry.detail

    unsafe = MappedVirtualDJAdapter(mapping.model_copy(update={"intensify_command":"system delete everything", "dry_run":False}))
    assert "deny list" in unsafe.apply_intent(decision).detail

    live = MappedVirtualDJAdapter(mapping.model_copy(update={"dry_run":False}))
    monkeypatch.setattr(live, "execute", lambda command: "ok")
    assert live.apply_intent(decision).applied is True
    assert live.capabilities.semantic_energy_control is True


def test_artnet_packet_encoding_and_lighting_dry_run(monkeypatch):
    from roompulse_core.lighting import (
        ArtNetLightingAdapter,
        LightingSceneMapping,
        build_artnet_dmx_packet,
    )
    from roompulse_core.policy import PolicyAction, PolicyDecision

    packet = build_artnet_dmx_packet(0, {1: 255, 3: 128}, sequence=1)
    assert packet.startswith(b"Art-Net\0\x00P\x00\x0e")
    assert packet[12] == 1
    assert packet[16:18] == b"\x00\x04"
    assert packet[18:] == b"\xff\x00\x80\x00"
    mapping = LightingSceneMapping(intensify_scene={1: 255}, dry_run=True)
    adapter = ArtNetLightingAdapter(mapping=mapping)
    decision = PolicyDecision(action=PolicyAction.INTENSIFY_AFTER_SECTION, intensity_delta=1, suppress_intensification=False, requires_human_confirmation=False, transition_timing="next", rationale="test", confidence=1)
    assert "dry_run" in adapter.apply_policy_decision(decision).detail
    mapping = mapping.model_copy(update={"dry_run": False})
    adapter = ArtNetLightingAdapter(mapping=mapping)
    monkeypatch.setattr(adapter, "send_scene", lambda scene: b"packet")
    assert adapter.apply_policy_decision(decision).applied is True


def test_sound_environmental_and_pos_integrations_are_aggregate_only():
    from roompulse_core.venue_integrations import (
        build_environmental_context,
        normalize_environmental_sensor,
        normalize_pos_aggregate,
        normalize_sound_level,
    )

    sound = normalize_sound_level({"spl_db": 85})
    assert sound["loudness"] == pytest.approx((85 - 55) / 55)
    env = normalize_environmental_sensor({"temperature_c": 24, "humidity_percent": 50, "co2_ppm": 900})
    assert env["humidity_ratio"] == pytest.approx(0.5)
    pos = normalize_pos_aggregate({"bucket":"2026-01-02T03", "orders_count":12, "bar_queue_length":4, "service_capacity":8})
    assert 0 < pos["bar_pressure"] <= 1
    context = build_environmental_context(sound={"spl_db":85}, environmental={"co2_ppm":900}, pos={"orders_count":4})
    assert context.loudness > 0
    assert context.co2_ppm == 900
    assert context.pos_order_rate >= 0
    with pytest.raises(ValueError):
        normalize_sound_level({"raw_audio":"pcm"})
    with pytest.raises(ValueError):
        normalize_pos_aggregate({"transaction_id":"abc", "orders_count":1})
    with pytest.raises(ValueError):
        normalize_pos_aggregate({"bucket":"2026-01-02T03:04:05Z", "orders_count":1})


def test_experiment_assignment_and_difference_in_differences_validation():
    from roompulse_core.experimentation import (
        ExperimentObservation,
        assign_experiment_arm,
        create_experiment_validation_attestation,
        evaluate_experiment,
    )

    assert assign_experiment_arm("unit-a", "exp") == assign_experiment_arm("unit-a", "exp")
    observations = []
    for index in range(4):
        treatment_key = f"treatment-{index}"
        control_key = f"control-{index}"
        for unit, arm, lift in [(treatment_key,"treatment",0.2),(control_key,"control",0.0)]:
            observations.extend([
                ExperimentObservation(unit_key=unit, arm=arm, period="baseline", track_section="buildup", engagement_score=0.5),
                ExperimentObservation(unit_key=unit, arm=arm, period="followup", track_section="buildup", engagement_score=0.5+lift),
            ])
    metrics = evaluate_experiment(observations, min_units_per_arm=2)
    assert metrics["effect"] == pytest.approx(0.2)
    assert metrics["result"] == "pass"
    secret, _ = generate_keypair()
    att = create_experiment_validation_attestation(secret, "target", observations)
    assert att.content.payload["result"] == "pass"
    assert "unit-a" not in json.dumps(att.content.payload)
    sparse = evaluate_experiment(observations[:4], min_units_per_arm=2)
    assert sparse["result"] == "inconclusive"


def test_venue_calibration_fit_and_apply():
    from roompulse_core.calibration import (
        CalibrationObservation,
        apply_venue_calibration,
        calibration_summary,
        fit_venue_calibration,
    )
    from roompulse_core.room_state import ZoneMetrics, ZoneRole

    observations = [
        CalibrationObservation(zone_id="floor", sensor_occupancy=8, manual_occupancy=10, observed_capacity=40),
        CalibrationObservation(zone_id="floor", sensor_occupancy=10, manual_occupancy=12, observed_capacity=40),
        CalibrationObservation(zone_id="floor", sensor_occupancy=12, manual_occupancy=15, observed_capacity=40),
    ]
    profile = fit_venue_calibration(observations)
    assert profile.zones["floor"].capacity == 40
    zone = ZoneMetrics(zone_id="floor", role=ZoneRole.DANCEFLOOR, occupancy=10, active_ratio=0.5, motion_energy=0.5, beat_alignment=0.5, phase_coherence=0.5, density=0.1, turbulence=0.1)
    calibrated = apply_venue_calibration([zone], profile)[0]
    assert calibrated.occupancy > zone.occupancy
    assert calibrated.density >= zone.density
    assert calibration_summary(profile)["zones"]["floor"]["sample_count"] == 3


def test_operator_dashboard_served_and_audit_chain_verifies(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    secret, _ = generate_keypair()
    store = NodeStore(tmp_path / "dashboard.sqlite3")
    publish_local_artifact(make_artifact(secret), store)
    client = TestClient(create_app(store))
    page = client.get("/")
    assert page.status_code == 200
    assert "RoomPulse operator" in page.text
    assert "strict-serverless" in page.text
    audit = client.get("/audit/verify").json()
    assert audit["valid"] is True
    assert audit["entry_count"] >= 1
    store.close()


def test_sensor_fusion_combines_camera_and_wifi_without_summing_same_people():
    from roompulse_core.fusion import fuse_zone_metrics
    from roompulse_core.room_state import ZoneMetrics, ZoneRole

    camera = ZoneMetrics(zone_id="floor", role=ZoneRole.DANCEFLOOR, occupancy=10, active_ratio=.5, motion_energy=.6, beat_alignment=.7, phase_coherence=.4, density=.2, turbulence=.1, entries=2, camera_confidence=.8)
    wifi = ZoneMetrics(zone_id="floor", role=ZoneRole.OTHER, occupancy=12, active_ratio=.4, motion_energy=.4, beat_alignment=0, phase_coherence=0, density=.3, turbulence=.2, entries=1, camera_confidence=.5)
    fused = fuse_zone_metrics([camera, wifi])[0]
    assert 10 <= fused.occupancy <= 12
    assert fused.entries == 2
    assert fused.camera_confidence > camera.camera_confidence
    assert fused.role == ZoneRole.DANCEFLOOR


def test_control_loop_can_include_guarded_lighting_result():
    from roompulse_core.control_loop import run_control_step
    from roompulse_core.lighting import ArtNetLightingAdapter, LightingSceneMapping
    from roompulse_core.playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
    from roompulse_core.room_state import EnvironmentalContext, ZoneMetrics, ZoneRole

    zone = ZoneMetrics(zone_id="floor", role=ZoneRole.DANCEFLOOR, occupancy=20, active_ratio=.55, motion_energy=.6, beat_alignment=.65, phase_coherence=.55, density=.2, turbulence=.1, camera_confidence=.9)
    lighting = ArtNetLightingAdapter(mapping=LightingSceneMapping(intensify_scene={1:255}, dry_run=True))
    result = run_control_step([zone], EnvironmentalContext(track_section="buildup"), GuardedPlaybackOrchestrator(SimulatedPlaybackAdapter()), lighting_adapter=lighting, check_resources=False)
    assert result["lighting_result"]["adapter"] == "artnet-lighting"
    assert "dry_run" in result["lighting_result"]["detail"]


def test_untrusted_third_party_revocation_cannot_revoke_target(tmp_path):
    from roompulse_core.rollback import create_rollback

    target_secret, target_public = generate_keypair()
    attacker_secret, attacker_public = generate_keypair()
    store = NodeStore(tmp_path / "revocation-security.sqlite3")
    target = make_artifact(target_secret)
    ingest_artifact_bytes(target.to_json_bytes(), store, {target_public})
    attack = create_rollback(attacker_secret, target.artifact_id, None, "malicious revocation")
    ingest_artifact_bytes(attack.to_json_bytes(), store, {target_public, attacker_public})
    assert store.artifact_status(target.artifact_id) == "validated"
    store.close()


def test_ordered_trusted_revocation_survives_target_reingest_and_blocks_queue(tmp_path):
    from roompulse_core.rollback import create_rollback

    revoker_secret, revoker_public = generate_keypair()
    publisher_secret, publisher_public = generate_keypair()
    store = NodeStore(tmp_path / "revocation-order.sqlite3")
    target = make_artifact(publisher_secret)
    rollback = create_rollback(revoker_secret, target.artifact_id, None, "failed validation")
    ingest_artifact_bytes(rollback.to_json_bytes(), store, {revoker_public}, trusted_revokers={revoker_public})
    result = ingest_artifact_bytes(target.to_json_bytes(), store, {publisher_public}, trusted_revokers={revoker_public})
    assert result.status == "validated"
    assert store.artifact_status(target.artifact_id) == "revoked"
    with pytest.raises(ValueError, match="revoked artifact"):
        store.enqueue_publication(target.artifact_id)
    store.close()


def test_cli_transform_and_catalog_head_workflows(tmp_path, capsys):
    from roompulse_core.cli import main

    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text(json.dumps([
        {"zone_id":"floor","occupancy":10,"active_ratio":.5,"motion_energy":.5,"camera_confidence":.8},
        {"zone_id":"floor","occupancy":12,"active_ratio":.4,"motion_energy":.4,"camera_confidence":.5},
    ]))
    assert main(["fuse-metrics", str(metrics_path)]) == 0
    fused = json.loads(capsys.readouterr().out)
    assert len(fused) == 1
    assert fused[0]["zone_id"] == "floor"

    observations_path = tmp_path / "calibration.json"
    observations_path.write_text(json.dumps([
        {"zone_id":"floor","sensor_occupancy":8,"manual_occupancy":10},
        {"zone_id":"floor","sensor_occupancy":10,"manual_occupancy":12},
    ]))
    assert main(["calibrate", str(observations_path)]) == 0
    calibration = json.loads(capsys.readouterr().out)
    assert calibration["summary"]["zones"]["floor"]["sample_count"] == 2

    secret, _public = generate_keypair()
    valid_artifact_id = make_artifact(secret).artifact_id
    assert main(["catalog-head-payload", valid_artifact_id, "--sequence-hint", "3"]) == 0
    head = json.loads(capsys.readouterr().out)
    assert head["schema"] == "roompulse.catalog-head.v1"
    assert head["sequence_hint"] == 3


def test_node_config_is_typed_strict_and_resolves_relative_paths(tmp_path):
    from roompulse_core.config import load_node_config

    _secret, public = generate_keypair()
    config_path = tmp_path / "node.yaml"
    config_path.write_text(
        "node_id: venue-a\n"
        "data_dir: data\n"
        "trust:\n"
        f"  accepted_signers: ['{public}']\n"
        "api:\n"
        "  operator_token_file: token\n"
    )
    config = load_node_config(config_path)
    assert config.node_id == "venue-a"
    assert config.data_dir == tmp_path / "data"
    assert config.api.operator_token_file == tmp_path / "token"
    assert config.trust.accepted_signers == [public]
    bad_path = tmp_path / "bad.yaml"
    bad_path.write_text("strict_serverless: false\n")
    with pytest.raises(ValueError):
        load_node_config(bad_path)


def test_operator_token_file_requires_private_permissions(tmp_path):
    from roompulse_core.config import read_operator_token

    token_path = tmp_path / "token"
    token_path.write_text("0123456789abcdef")
    token_path.chmod(0o600)
    assert read_operator_token(token_path) == "0123456789abcdef"
    token_path.chmod(0o644)
    with pytest.raises(ValueError, match="group/others"):
        read_operator_token(token_path)


def test_operator_api_bearer_auth_security_headers_and_body_limit(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import MAX_CONTROL_ZONES, create_app

    store = NodeStore(tmp_path / "api-security.sqlite3")
    app = create_app(store, operator_token="0123456789abcdef", max_body_bytes=32768)
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200
    unauthorized = client.get("/catalog")
    assert unauthorized.status_code == 401
    wrong = client.get("/catalog", headers={"Authorization":"Bearer wrong"})
    assert wrong.status_code == 401
    authorized = client.get("/catalog", headers={"Authorization":"Bearer 0123456789abcdef"})
    assert authorized.status_code == 200
    assert authorized.headers["x-content-type-options"] == "nosniff"
    assert authorized.headers["cache-control"] == "no-store"
    assert "default-src 'self'" in authorized.headers["content-security-policy"]
    too_many_zones = [{"zone_id":f"z{i}","occupancy":0,"active_ratio":0,"motion_energy":0,"beat_alignment":0,"phase_coherence":0,"density":0,"turbulence":0} for i in range(MAX_CONTROL_ZONES + 1)]
    response = client.post("/control-step", headers={"Authorization":"Bearer 0123456789abcdef"}, json={"zones":too_many_zones})
    assert response.status_code == 422
    oversized = client.post("/control-step", headers={"Authorization":"Bearer 0123456789abcdef","Content-Type":"application/json"}, content=b'{"zones":[]}' + b" " * 40000)
    assert oversized.status_code == 413
    store.close()


def test_cli_keygen_secret_file_and_configured_store(tmp_path, capsys, monkeypatch):
    from roompulse_core.cli import main

    key_path = tmp_path / "secret.key"
    assert main(["keygen", "--secret-out", str(key_path)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert "secret_key_b64" not in output
    assert key_path.stat().st_mode & 0o777 == 0o600
    config_path = tmp_path / "node.yaml"
    config_path.write_text("data_dir: data\n")
    monkeypatch.chdir(tmp_path)
    assert main(["--config", str(config_path), "publish-sample", "--secret-file", str(key_path)]) == 0
    assert (tmp_path / "data" / "catalog.sqlite3").exists()


def test_cli_rejects_non_loopback_api_without_token(tmp_path, capsys):
    from roompulse_core.cli import main

    code = main(["--store", str(tmp_path / "catalog.sqlite3"), "serve-api", "--host", "0.0.0.0"])
    assert code == 2
    assert "requires an operator token" in capsys.readouterr().err


def test_bundle_writer_refuses_clobbering_nonmatching_directory(tmp_path):
    secret, _public = generate_keypair()
    artifact = make_artifact(secret)
    bundle = write_bundle(artifact, tmp_path / "bundle")
    assert write_bundle(artifact, bundle) == bundle
    other = make_artifact(secret, {"summary":"other"})
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        write_bundle(other, bundle)
    assert (bundle / "artifact.json").exists()


def test_publication_queue_exports_validated_artifacts_and_records_failures(tmp_path):
    from roompulse_core.bundles import artifact_storage_token, read_bundle
    from roompulse_core.publication import process_publication_queue

    secret, _public = generate_keypair()
    store = NodeStore(tmp_path / "catalog.sqlite3")
    artifact = make_artifact(secret)
    publish_local_artifact(artifact, store)
    results = process_publication_queue(store, tmp_path / "bundles")
    assert results[0]["status"] == "exported"
    token = artifact_storage_token(artifact.artifact_id)
    assert "/" not in token and "+" not in token and "=" not in token
    assert read_bundle(tmp_path / "bundles" / token).artifact_id == artifact.artifact_id
    assert store.queue_entries()[0]["status"] == "exported"
    quarantined = make_artifact(secret, {"summary":"quarantined"})
    store.upsert_artifact(quarantined, "quarantined")
    store.enqueue_publication(quarantined.artifact_id)
    failed = process_publication_queue(store, tmp_path / "bundles")
    assert any(row["status"] == "failed" for row in failed)
    store.close()


def test_network_endpoint_command_and_adapter_validation():
    from roompulse_core.network_utils import validate_http_endpoint, validate_network_command
    from roompulse_core.playback import VirtualDJNetworkControlAdapter

    assert validate_http_endpoint("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    with pytest.raises(ValueError):
        validate_http_endpoint("ftp://example")
    with pytest.raises(ValueError):
        validate_http_endpoint("http://user:pass@example")
    with pytest.raises(ValueError):
        validate_network_command("bad\r\ncommand")
    with pytest.raises(ValueError):
        VirtualDJNetworkControlAdapter("not-a-url")
    with pytest.raises(ValueError):
        VirtualDJNetworkControlAdapter(timeout=99)


def test_adapter_host_port_and_secret_file_permission_hardening(tmp_path):
    from roompulse_core.cli import main
    from roompulse_core.lighting import ArtNetLightingAdapter
    from roompulse_core.mixxx_adapter import MixxxOSCAdapter

    with pytest.raises(ValueError):
        ArtNetLightingAdapter(port=70000)
    with pytest.raises(ValueError):
        MixxxOSCAdapter(host="bad host")
    key_path = tmp_path / "secret"
    secret, _public = generate_keypair()
    key_path.write_text(secret)
    key_path.chmod(0o644)
    assert main(["--store", str(tmp_path / "db.sqlite3"), "publish-sample", "--secret-file", str(key_path)]) == 2


def test_privacy_gate_blocks_minute_precision_iso_timestamp():
    secret, _ = generate_keypair()
    artifact = make_artifact(secret, {"note": "event at 2026-01-02T03:04"})
    with pytest.raises(PrivacyGateError):
        enforce_public_privacy(artifact.content)


def test_artifact_json_size_limit_applies_before_parsing():
    with pytest.raises(ValueError, match="1 MiB"):
        SignedArtifact.from_json_bytes(b" " * 1_048_577)


def test_bundle_copy_omits_unmanifested_extra_files_and_bounds_reads(tmp_path):
    secret, _public = generate_keypair()
    artifact = make_artifact(secret)
    source = write_bundle(artifact, tmp_path / "source")
    (source / "extra.raw").write_bytes(b"x" * 10)
    copied = copy_bundle(source, tmp_path / "copies")
    assert (copied / "artifact.json").exists()
    assert not (copied / "extra.raw").exists()
    (copied / "artifact.json").write_bytes(b" " * 1_048_577)
    with pytest.raises(ValueError, match="input file exceeds"):
        read_bundle(copied)


def test_store_database_is_private_to_owner(tmp_path):
    store_path = tmp_path / "private" / "catalog.sqlite3"
    store = NodeStore(store_path)
    assert store_path.stat().st_mode & 0o777 == 0o600
    assert store_path.parent.stat().st_mode & 0o777 == 0o700
    store.close()


def test_control_loop_fails_closed_for_resource_critical_lighting_and_adapter_errors(monkeypatch):
    from roompulse_core.control_loop import run_control_step
    from roompulse_core.playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
    from roompulse_core.resource import ResourceMode, ResourceSnapshot
    from roompulse_core.room_state import EnvironmentalContext, ZoneMetrics, ZoneRole

    class BrokenLighting:
        name = "broken-lighting"
        def apply_policy_decision(self, decision):
            raise OSError("network down")

    class BrokenPlayback(SimulatedPlaybackAdapter):
        def apply_intent(self, decision):
            raise OSError("playback offline")

    zone = ZoneMetrics(zone_id="floor", role=ZoneRole.DANCEFLOOR, occupancy=20, active_ratio=.5, motion_energy=.5, beat_alignment=.5, phase_coherence=.5, density=.2, turbulence=.1, camera_confidence=.9)
    result = run_control_step([zone], EnvironmentalContext(), GuardedPlaybackOrchestrator(BrokenPlayback()), lighting_adapter=BrokenLighting(), check_resources=False)
    assert result["playback_result"]["applied"] is False
    assert "failed closed" in result["playback_result"]["detail"]
    assert result["lighting_result"]["applied"] is False
    assert "failed closed" in result["lighting_result"]["detail"]

    monkeypatch.setattr("roompulse_core.control_loop.snapshot_resources", lambda: ResourceSnapshot(load_per_cpu=2, memory_used_ratio=.5, cpu_count=4))
    critical = run_control_step([zone], EnvironmentalContext(), GuardedPlaybackOrchestrator(SimulatedPlaybackAdapter()), lighting_adapter=BrokenLighting(), check_resources=True)
    assert critical["resource"]["mode"] == ResourceMode.CRITICAL
    assert "resource mode is critical" in critical["lighting_result"]["detail"]


def test_store_serializes_concurrent_writes(tmp_path):
    import threading

    store = NodeStore(tmp_path / "concurrent.sqlite3")
    errors = []
    def writer(index):
        try:
            for item in range(20):
                store.record_control_event({"thread": index, "item": item}, None)
                store.audit("test", "write", {"thread": index, "item": item})
        except Exception as exc:  # noqa: BLE001 - test captures cross-thread failures
            errors.append(exc)
    threads = [threading.Thread(target=writer, args=(index,)) for index in range(4)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert errors == []
    assert len(store.control_events(500)) == 80
    assert store.verify_audit_chain()["valid"] is True
    store.close()


def test_operator_api_rate_limits_control_mutations(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    store = NodeStore(tmp_path / "rate-limit.sqlite3")
    client = TestClient(create_app(store, control_rate_limit_per_minute=1))
    payload = {"zones": []}
    assert client.post("/control-step", json=payload).status_code == 200
    limited = client.post("/control-step", json=payload)
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"
    store.close()


def test_publication_disk_budget_fails_closed(tmp_path):
    from roompulse_core.publication import process_publication_queue

    secret, _public = generate_keypair()
    store = NodeStore(tmp_path / "budget.sqlite3")
    artifact = make_artifact(secret)
    publish_local_artifact(artifact, store)
    results = process_publication_queue(store, tmp_path / "bundles", max_disk_bytes=1)
    assert results[0]["status"] == "failed"
    assert "disk budget" in results[0]["error"]
    store.close()


def test_frigate_aggregator_caps_track_memory_and_rejects_oversized_ids():
    from roompulse_core.camera_adapters import FrigateEventAggregator

    aggregator = FrigateEventAggregator(max_tracks=2)
    for index in range(5):
        aggregator.process_event({"type":"update","after":{"label":"person","id":f"id-{index}","current_zones":["floor"],"score":.8}}, at=100+index)
    assert len(aggregator.tracks) <= 2
    aggregator.process_event({"type":"update","after":{"label":"person","id":"x"*200,"current_zones":["floor"],"score":.8}}, at=200)
    assert len(aggregator.tracks) <= 2


def test_dashboard_assets_are_external_and_csp_disallows_inline(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    store = NodeStore(tmp_path / "assets.sqlite3")
    client = TestClient(create_app(store))
    page = client.get("/")
    assert '<script src="/static/dashboard.js" defer></script>' in page.text
    assert '<style>' not in page.text
    assert client.get("/static/dashboard.css").status_code == 200
    assert client.get("/static/dashboard.js").status_code == 200
    csp = page.headers["content-security-policy"]
    assert "unsafe-inline" not in csp
    store.close()


def test_cli_loopback_api_requires_token_or_explicit_insecure_opt_in(tmp_path, capsys):
    from roompulse_core.cli import main

    assert main(["--store", str(tmp_path / "catalog.sqlite3"), "serve-api"]) == 2
    assert "loopback API requires an operator token" in capsys.readouterr().err


def test_sbom_generation_contains_sorted_pypi_components(tmp_path):
    import subprocess
    import sys

    output = tmp_path / "sbom.json"
    result = subprocess.run(
        [sys.executable, "scripts/sbom.py", str(output)],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    sbom = json.loads(output.read_text())
    assert sbom["bomFormat"] == "CycloneDX"
    names = [component["name"].lower() for component in sbom["components"]]
    assert names == sorted(names)
    assert any(component["name"] == "roompulse-core" for component in sbom["components"])


def test_cli_generate_operator_token_file_is_private(tmp_path, capsys):
    from roompulse_core.cli import main

    token_path = tmp_path / "operator-token"
    assert main(["generate-operator-token", "--out", str(token_path)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert "operator_token" not in output
    token = token_path.read_text().strip()
    assert len(token) >= 32
    assert token_path.stat().st_mode & 0o777 == 0o600


def test_readiness_endpoint_reports_schema_audit_and_queue_state(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    store = NodeStore(tmp_path / "ready.sqlite3")
    client = TestClient(create_app(store))
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["schema_version"] == 2
    store.close()


def test_privacy_scan_handles_deeply_nested_values_iteratively():
    from roompulse_core.privacy import scan_value

    value = {}
    current = value
    for index in range(1500):
        current["child"] = {}
        current = current["child"]
    scan_value(value)


def test_catalog_head_validation_rejects_invalid_and_oversized_payloads():
    import base64

    from roompulse_core.catalog_head import CatalogHeadError, validate_catalog_head_payload

    valid_id = base64.b64encode(b"x" * 32).decode()
    payload = validate_catalog_head_payload({"schema":"roompulse.catalog-head.v1","catalog_artifact_id":valid_id})
    assert payload["schema"] == "roompulse.catalog-head.v1"
    with pytest.raises(CatalogHeadError):
        validate_catalog_head_payload({"schema":"other","catalog_artifact_id":valid_id})
    with pytest.raises(CatalogHeadError):
        validate_catalog_head_payload({"schema":"roompulse.catalog-head.v1","catalog_artifact_id":valid_id,"catalog_torrent_infohash":"not-hex"})
    with pytest.raises(CatalogHeadError):
        validate_catalog_head_payload({"schema":"roompulse.catalog-head.v1","catalog_artifact_id":"x"*2000})


def test_revoked_artifact_cannot_be_republished_or_status_regressed(tmp_path):
    from roompulse_core.rollback import create_rollback

    secret, public = generate_keypair()
    store = NodeStore(tmp_path / "terminal-revocation.sqlite3")
    artifact = make_artifact(secret)
    rollback = create_rollback(secret, artifact.artifact_id, None, "bad evidence")
    ingest_artifact_bytes(rollback.to_json_bytes(), store, {public})
    ingest_artifact_bytes(artifact.to_json_bytes(), store, {public})
    assert store.artifact_status(artifact.artifact_id) == "revoked"
    with pytest.raises(ValueError, match="must not be republished"):
        publish_local_artifact(artifact, store)
    with pytest.raises(ValueError, match="terminal"):
        store.upsert_artifact(artifact, "validated")
    store.close()


def test_agent_proposal_cannot_overwrite_validated_catalog_status(tmp_path):
    secret, public = generate_keypair()
    store = NodeStore(tmp_path / "agent-status.sqlite3")
    artifact = make_artifact(secret)
    ingest_artifact_bytes(artifact.to_json_bytes(), store, {public})
    service = RoomPulseAgentService(store)
    with pytest.raises(ValueError, match="already exists"):
        service.submit_artifact_proposal(artifact.to_json_bytes().decode(), "agent", scope="contributor")
    assert store.artifact_status(artifact.artifact_id) == "validated"
    store.close()


def test_store_backup_is_consistent_owner_only_and_non_destructive(tmp_path):
    secret, _public = generate_keypair()
    store = NodeStore(tmp_path / "source.sqlite3")
    artifact = make_artifact(secret)
    store.upsert_artifact(artifact, "validated")
    store.audit("test", "backup-source")
    backup = store.backup_to(tmp_path / "backup.sqlite3")
    import os

    assert os.stat(backup).st_mode & 0o777 == 0o600
    restored = NodeStore(backup)
    assert restored.get_artifact(artifact.artifact_id) is not None
    assert restored.verify_audit_chain()["valid"] is True
    with pytest.raises(FileExistsError):
        store.backup_to(backup)
    restored.close()
    store.close()


def test_operator_metrics_endpoint_requires_auth_and_exports_store_counters(tmp_path):
    api = pytest.importorskip("fastapi")
    testclient = pytest.importorskip("fastapi.testclient")
    _ = api
    secret, public = generate_keypair()
    from roompulse_core.api import create_app

    store = NodeStore(tmp_path / "metrics.sqlite3")
    ingest_artifact_bytes(make_artifact(secret).to_json_bytes(), store, {public})
    app = create_app(store, operator_token="operator-token-32-characters")
    client = testclient.TestClient(app)
    assert client.get("/metrics").status_code == 401
    response = client.get("/metrics", headers={"Authorization": "Bearer operator-token-32-characters"})
    assert response.status_code == 200
    assert "roompulse_catalog_artifacts" in response.text
    assert 'status="validated"' in response.text
    assert "roompulse_audit_valid 1" in response.text
    store.close()


def test_torrent_peer_cache_and_manifest_are_private_and_valid_json(tmp_path):
    lt = pytest.importorskip("libtorrent")
    _ = lt
    from roompulse_core.torrenting import LibtorrentSeedDaemon

    daemon = LibtorrentSeedDaemon(peer_cache_path=tmp_path / "state" / "peers.json", state_dir=tmp_path / "state")
    daemon.known_peers = [("127.0.0.1", 6881)]
    daemon.save_peer_cache()
    cache = tmp_path / "state" / "peers.json"
    assert cache.stat().st_mode & 0o777 == 0o600
    assert json.loads(cache.read_text()) == [["127.0.0.1", 6881]]
    daemon.stop()


def test_sqlite_store_and_wal_sidecars_are_owner_only(tmp_path):
    store = NodeStore(tmp_path / "private.sqlite3")
    store.audit("test", "permissions")
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(tmp_path / "private.sqlite3") + suffix)
        if path.exists():
            assert path.stat().st_mode & 0o777 == 0o600
    store.close()


def test_secure_share_reconstruction_rejects_noncanonical_or_out_of_field_values():
    from roompulse_core.secure_aggregation import (
        SecureAggregationError,
        combine_secure_shares,
        split_numeric_parameters,
    )

    material = split_numeric_parameters({"x": [1.0]}, 2, 3)
    shares = material["shares"][:2]
    shares[0]["parameters"]["x"][0] = "9" * 100
    with pytest.raises(SecureAggregationError, match="canonical field-element"):
        combine_secure_shares(shares, 2)
    material = split_numeric_parameters({"x": [1.0]}, 2, 3)
    shares = material["shares"][:2]
    shares[0]["parameters"]["x"][0] = str(2**127 - 1)
    with pytest.raises(SecureAggregationError, match="prime field"):
        combine_secure_shares(shares, 2)


def test_control_daemon_processes_one_metrics_iteration_and_records_event(tmp_path, capsys):
    from roompulse_core.cli import main

    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text(json.dumps({"zones":[{
        "zone_id":"floor","role":"dancefloor","occupancy":5,"active_ratio":.5,"motion_energy":.5,
        "beat_alignment":.5,"phase_coherence":.5,"density":.3,"turbulence":.1,"confidence":.8
    }]}))
    store_path = tmp_path / "control.sqlite3"
    assert main([
        "--store", str(store_path), "control-daemon", "--metrics-json", str(metrics_path),
        "--iterations", "1", "--interval", "0.1"
    ]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "completed"
    store = NodeStore(store_path)
    assert len(store.control_events()) == 1
    assert store.verify_audit_chain()["valid"] is True
    store.close()


def test_control_daemon_requires_metrics_source(tmp_path, capsys):
    from roompulse_core.cli import main

    assert main(["--store", str(tmp_path / "control.sqlite3"), "control-daemon", "--iterations", "1"]) == 2
    assert "at least one zone metrics source" in capsys.readouterr().err


def test_rate_limited_playback_adapter_blocks_repeated_non_maintain_commands():
    from roompulse_core.playback import RateLimitedPlaybackAdapter, SimulatedPlaybackAdapter
    from roompulse_core.policy import PolicyDecision

    adapter = RateLimitedPlaybackAdapter(SimulatedPlaybackAdapter(), cooldown_seconds=60)
    decision = PolicyDecision(
        action="intensify-after-section", intensity_delta=1, confidence=.9,
        transition_timing="post-drop-or-next-phrase", requires_human_confirmation=False,
        suppress_intensification=False, rationale="test"
    )
    first = adapter.apply_intent(decision)
    second = adapter.apply_intent(decision)
    assert first.applied is True
    assert second.applied is False
    assert "cooldown" in second.detail


def test_control_daemon_skips_stale_json_metrics(tmp_path, capsys):
    from roompulse_core.cli import main

    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text('{"zones":[]}')
    stale_time = time.time() - 120
    os.utime(metrics_path, (stale_time, stale_time))
    assert main([
        "--store", str(tmp_path / "control.sqlite3"), "control-daemon", "--metrics-json", str(metrics_path),
        "--iterations", "1", "--interval", "0.1", "--max-input-age", "5"
    ]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "skipped"
    assert "stale" in output["source_errors"][0]


def test_safetensors_model_parameters_participate_in_robust_aggregation():
    pytest.importorskip("safetensors")
    from roompulse_core.federated import aggregate_model_artifacts, extract_numeric_parameters
    from roompulse_core.model_payloads import encode_safetensors_tensors

    encoded = encode_safetensors_tensors({"weights": [1.0, 3.0]})
    extracted = extract_numeric_parameters({"parameters_safetensors": encoded})
    assert extracted == {"weights": [1.0, 3.0]}
    secret, public = generate_keypair()
    content = ArtifactContent(
        artifact_type="model_update",
        created_bucket="2026-01-02T03",
        publisher_pubkey=public,
        license="AGPL-3.0-or-later",
        payload={"parameters_safetensors": encoded},
    )
    artifact = SignedArtifact.from_content(content, [sign_content(content, secret)])
    result = aggregate_model_artifacts([artifact])
    assert result["input_updates"] == 1
    assert result["parameters"]["weights"] == [1.0, 3.0]


def test_cli_validation_and_quorum_gated_model_aggregation(tmp_path, capsys):
    from roompulse_core.cli import main

    publisher_secret, publisher_public = generate_keypair()
    validator_secret, validator_public = generate_keypair()
    validator_key = tmp_path / "validator.key"
    validator_key.write_text(validator_secret)
    validator_key.chmod(0o600)
    model_content = ArtifactContent(
        artifact_type="model_update", created_bucket="2026-01-02T03", publisher_pubkey=publisher_public,
        license="AGPL-3.0-or-later", payload={"parameters":{"weights":[1.0,2.0]}}
    )
    model = SignedArtifact.from_content(model_content, [sign_content(model_content, publisher_secret)])
    store_path = tmp_path / "trust.sqlite3"
    store = NodeStore(store_path)
    store.upsert_artifact(model, "validated")
    store.close()
    config_path = tmp_path / "node.yaml"
    config_path.write_text(
        "trust:\n"
        f"  accepted_signers: ['{publisher_public}']\n"
        f"  accepted_validators: ['{validator_public}']\n"
        "  validator_quorum: 1\n"
    )
    assert main([
        "--config", str(config_path), "--store", str(store_path), "publish-validation", model.artifact_id,
        "--result", "pass", "--secret-file", str(validator_key)
    ]) == 0
    capsys.readouterr()
    assert main(["--config", str(config_path), "--store", str(store_path), "aggregate-models", "--include-rejected"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["adopted_updates"] == 1
    assert output["input_updates"] == 1
    assert output["parameters"]["weights"] == [1.0, 2.0]


def test_model_aggregation_rejects_missing_validator_quorum(tmp_path, capsys):
    from roompulse_core.cli import main

    publisher_secret, publisher_public = generate_keypair()
    model_content = ArtifactContent(
        artifact_type="model_update", created_bucket="2026-01-02T03", publisher_pubkey=publisher_public,
        license="AGPL-3.0-or-later", payload={"parameters":{"weights":[1.0]}}
    )
    model = SignedArtifact.from_content(model_content, [sign_content(model_content, publisher_secret)])
    store_path = tmp_path / "no-quorum.sqlite3"
    store = NodeStore(store_path)
    store.upsert_artifact(model, "validated")
    store.close()
    config_path = tmp_path / "node.yaml"
    config_path.write_text(
        "trust:\n"
        f"  accepted_signers: ['{publisher_public}']\n"
        "  validator_quorum: 1\n"
    )
    assert main(["--config", str(config_path), "--store", str(store_path), "aggregate-models", "--include-rejected"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["adopted_updates"] == 0
    assert output["input_updates"] == 0
    assert output["rejected"][0]["reason"] == "missing trusted publisher or validator quorum"


def test_emergency_stop_blocks_api_and_daemon_control(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app
    from roompulse_core.cli import main

    store_path = tmp_path / "emergency.sqlite3"
    assert main(["--store", str(store_path), "emergency-stop"]) == 0
    store = NodeStore(store_path)
    client = TestClient(create_app(store))
    response = client.post("/control-step", json={"zones": []})
    assert response.status_code == 200
    assert response.json()["emergency_stop"] is True
    assert response.json()["playback_result"]["applied"] is False
    assert "emergency stop" in response.json()["playback_result"]["detail"]
    assert client.get("/emergency-stop").json()["engaged"] is True
    store.close()

    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text(json.dumps({"zones":[{
        "zone_id":"floor","role":"dancefloor","occupancy":5,"active_ratio":.5,"motion_energy":.5,
        "beat_alignment":.5,"phase_coherence":.5,"density":.3,"turbulence":.1,"confidence":.8
    }]}))
    assert main([
        "--store", str(store_path), "control-daemon", "--metrics-json", str(metrics_path),
        "--iterations", "1", "--interval", "0.1"
    ]) == 0
    store = NodeStore(store_path)
    event = json.loads(store.control_events(1)[0]["event_json"])
    assert event["emergency_stop"] is True
    assert event["playback_result"]["applied"] is False
    store.close()
    assert main(["--store", str(store_path), "release-emergency-stop"]) == 0
    store = NodeStore(store_path)
    assert store.get_node_state("emergency_stop") == "released"
    store.close()


def test_store_schema_migrates_to_version_two(tmp_path):
    store = NodeStore(tmp_path / "schema.sqlite3")
    assert store.schema_version() == 2
    store.close()


def test_dashboard_contains_authenticated_emergency_stop_controls():
    from importlib import resources

    html = resources.files("roompulse_core.static").joinpath("dashboard.html").read_text()
    js = resources.files("roompulse_core.static").joinpath("dashboard.js").read_text()
    assert "emergency-toggle" in html
    assert "/emergency-stop/engage" in js
    assert "/emergency-stop/release" in js
    assert "confirm(" in js


def test_metrics_exports_emergency_stop_state(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from roompulse_core.api import create_app

    store = NodeStore(tmp_path / "metrics-emergency.sqlite3")
    store.set_node_state("emergency_stop", "engaged")
    client = TestClient(create_app(store))
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "roompulse_emergency_stop_engaged 1" in response.text
    store.close()
