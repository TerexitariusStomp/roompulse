# RoomPulse

RoomPulse is an offline-first, privacy-preserving, AGPL-3.0-or-later adaptive music control-plane prototype for physical venues.

It is strict-serverless: no required central server, tracker, cloud bucket, relay, hosted update service, or remote control authority. Manual bundle export/import is always available as the degraded synchronization mode. Optional libtorrent/DHT exchange is scoped behind explicit local configuration.

The repository now contains tested implementations for the full prototype roadmap. It is still a prototype foundation, not a venue-certified production system: live deployment still requires venue-specific validation, legal/privacy review, music-licensing review, commissioning, and operator-controlled rollout.

## Implemented roadmap coverage

### Privacy-preserving federated artifacts

- Signed canonical artifacts with Ed25519 verification, artifact identity checks, bundle hash validation, and a deterministic public-privacy gate.
- SQLite catalog, FTS search, publication queue, control-event history, and hash-chained audit log with verification.
- Trusted publisher/validator policy, artifact-age enforcement, validation-attestation quorum, explicit revocation authority, rollback application, and publication blocking for revoked artifacts.
- Deterministic replay metrics, validation attestations, section-aware experiment validation, and difference-in-differences evidence summaries.
- Threshold secret-sharing primitives for small fixed-point federated model updates. This is a cryptographic building block, not a complete asynchronous secure-aggregation protocol.
- Robust coordinatewise-median prototype aggregation for small numeric model updates.

### Aggregate-only perception and venue sensing

- Capability-first zone-metrics normalization shared by camera/NVR/vendor inputs.
- RTSP/OpenCV motion baseline for offline experimentation.
- ONVIF event parsing/pulling, Frigate-style event aggregation, ModelPipe JSONL normalization, and rejection of snapshots, clips, faces, embeddings, track IDs, and device identifiers at the input boundary.
- Aggregate Wi-Fi CSI/radar-style sensing normalization with per-device identifier rejection.
- Confidence-weighted multi-sensor fusion that avoids summing the same people across overlapping camera/Wi-Fi observations.
- Aggregate-only sound-level, environmental, lighting-feedback, and POS-pressure normalization. POS/customer identifiers, precise transaction timestamps, payment data, raw audio, precise location, and device identifiers are rejected.
- Transparent venue calibration profiles fitted from aggregate manual-versus-sensor occupancy observations.

### Guarded venue control

- Multi-zone room-state estimation with participation, beat alignment, coherence, density, turbulence, confidence, and safety-risk heuristics.
- Safety-first DJ-craft policy baseline with explicit transition timing, bounded intensity, suppression rules, and human-confirmation requirements.
- Resource governor protecting live DJ/audio workloads from background synchronization.
- Guarded playback adapter boundary, simulated adapter, official VirtualDJ Network Control HTTP client, and binary OSC 1.0 Mixxx adapter.
- Semantic playback mapping validation: explicit command slots, allow/deny validation, transition timing validation, bounded intensity, human-confirmation blocking, and dry-run defaults.
- Explicit Art-Net DMX lighting integration with validated scenes, dry-run defaults, and optional guarded control-loop wiring.
- Local operator dashboard showing aggregate room state, control events, guarded simulation, publication queue, catalog status, and audit-chain integrity.

### Strict-serverless distribution

- Manual signed-bundle export/import and copy replication.
- Optional trackerless libtorrent bundle backend.
- Persistent seed manifest recovery, direct-peer cache refresh/reconnect, seed pause/resume, bandwidth caps, and resource-governor integration.
- Privacy-scanned BEP44 mutable catalog-head payload construction plus a libtorrent DHT client boundary.
- Direct-peer torrent download fallback without trackers or relays. DHT bootstrapping still requires reachable explicitly configured DHT nodes or peers.

## Operator dashboard

For local development with explicit unauthenticated loopback access:

```bash
uv run roompulse serve-api --allow-unauthenticated-loopback --host 127.0.0.1 --port 8787
```

For a hardened local/pilot deployment, generate an owner-only token file and configure or pass it to the API:

```bash
uv run roompulse generate-operator-token --out ./operator-token
chmod 600 ./operator-token
uv run roompulse serve-api --operator-token-file ./operator-token
```

Open `http://127.0.0.1:8787/`. The dashboard prompts for the bearer token when required. Non-loopback API binding requires both bearer authentication and TLS certificate/key files. The dashboard is local-first and dependency-free; it displays aggregate state only, and the control button runs the simulated guarded playback adapter rather than real playback or lighting.

Design and product context are recorded in `DESIGN.md`, `.impeccable/design.json`, and `PRODUCT.md`.

## Command workflows

### Keys, artifacts, replication, and catalog

```bash
uv run roompulse keygen --secret-out ./publisher-secret.key
uv run roompulse generate-operator-token --out ./operator-token
uv run roompulse publish-sample --secret-file ./publisher-secret.key
uv run roompulse search aggregate
uv run roompulse queue
uv run roompulse audit
uv run roompulse process-queue ./published-bundles
uv run roompulse export <artifact-id> ./bundles
uv run roompulse import-bundle ./bundles/<bundle> \
  --trusted-key <publisher-public-key> \
  --trusted-revoker <revoker-public-key>
```

`--trusted-key` controls catalog adoption trust. `--trusted-revoker` is separate: an artifact publisher may revoke its own artifact, but third-party revocations are ignored unless the revoker is explicitly trusted. Revoked artifacts cannot enter the publication queue.

### Sensor fusion and calibration

`fuse-metrics` accepts a JSON list of aggregate zone metrics:

```bash
uv run roompulse fuse-metrics zone-metrics.json
```

`calibrate` accepts a JSON list such as:

```json
[
  {"zone_id": "floor", "sensor_occupancy": 8, "manual_occupancy": 10, "observed_capacity": 40},
  {"zone_id": "floor", "sensor_occupancy": 10, "manual_occupancy": 12, "observed_capacity": 40}
]
```

Then run:

```bash
uv run roompulse calibrate calibration-observations.json
```

The output includes the transparent profile and a compact summary. Calibration changes local aggregate estimates; it does not rewrite raw sensor history.

### Experiment evidence

`experiment-summary` accepts local aggregate observations containing `unit_key`, `arm`, `period`, `track_section`, `engagement_score`, and optional `confidence`:

```bash
uv run roompulse experiment-summary experiment-observations.json --min-units-per-arm 2
```

The result is difference-in-differences evidence over aggregate section/time windows. It is not proof of causality and must not use person identifiers as units.

### Torrent seeding and catalog heads

Create a trackerless torrent for a bundle:

```bash
uv run roompulse make-torrent ./bundles/<bundle> var/roompulse/seeds/bundle.torrent
```

Start the persistent seed-daemon boundary:

```bash
uv run roompulse seed-daemon \
  --bundle-dir ./bundles/<bundle> \
  --torrent var/roompulse/seeds/bundle.torrent \
  --state-dir var/roompulse/seeds \
  --peer-cache var/roompulse/seeds/peers.json \
  --run-seconds 60
```

Use `--dht-node host:port` for explicitly known bootstrap nodes when needed. The daemon persists seed manifests and peer-cache hints, applies bandwidth caps, and can pause background seeding when the resource governor says the host is busy.

Build a privacy-scanned catalog-head payload:

```bash
uv run roompulse catalog-head-payload <catalog-artifact-id> \
  --catalog-torrent-infohash <hex-infohash> \
  --sequence-hint 1
```

The BEP44 client boundary is in `roompulse_core.catalog_head`; catalog heads contain small public metadata pointers only, never artifacts, precise timestamps, private venue state, or executable peer payloads.

## Development and verification

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev,mcp,perception,mqtt,api,torrent]'
uv lock
uv run pytest -q
uv run ruff check src tests scripts
uv run python scripts/license_audit.py
uv run python scripts/first_party_ratio.py
uv run python scripts/offline_demo.py
uv run python scripts/control_demo.py
uv run python scripts/release_check.py
```

## Safety and privacy posture

Publish only public-anonymized signed artifacts. Raw media, identity-bearing fields, persistent device identifiers, exact timestamps, precise location, floor plans, POS/customer data, and executable peer payloads are blocked by the deterministic privacy gate. The gate is necessary but not sufficient: anonymity, privacy-unit correctness, differential privacy, consent, music licensing, accessibility, lighting safety, and local law still require independent review.

AI agents are untrusted proposal/validation helpers. They can inspect public artifacts and submit signed proposals only when explicitly scoped; they cannot bypass publication, privacy, safety, revocation, resource, or human-confirmation gates.

The API uses strict typed configuration, optional bearer authentication, TLS requirements for non-loopback binding, security headers, external dashboard assets, body-size limits, rate limits, and fail-closed local error handling. Playback and lighting mappings are dry-run by default. Before any real execution, an operator must explicitly configure and validate venue-specific semantic mappings, transition timing, intensity bounds, emergency-stop behavior, and human override procedures.

## Remaining production hardening

The roadmap implementation is complete at the prototype-boundary level, but these items remain required before live deployment claims:

- vendor-specific field validation for each camera/NVR/analytics deployment;
- venue-specific playback and lighting commissioning with real emergency-stop tests;
- federated secure-aggregation protocol orchestration beyond the threshold-share primitive;
- large-scale NAT/DHT connectivity measurement and deployment-specific peer bootstrap operations;
- independent privacy, security, accessibility, music-licensing, and local legal review;
- longitudinal venue calibration and causal evaluation with sufficient aggregate sample sizes;
- independent release-engineering review beyond the included SBOM/release gate, dependency vulnerability review, and site-specific operational runbooks.
