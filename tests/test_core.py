from __future__ import annotations

import json

import pytest

from roompulse_core.agent import AgentPermissionError, RoomPulseAgentService
from roompulse_core.artifacts import ArtifactContent, SignedArtifact
from roompulse_core.bundles import read_bundle, write_bundle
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
