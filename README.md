# RoomPulse

RoomPulse is an offline-first, privacy-preserving, AGPL-3.0-or-later adaptive music control-plane prototype for physical venues.

The current implementation is an early vertical slice of the decentralized control plane, not a deployable nightclub product.

## Implemented foundations

- signed, privacy-gated public-anonymized artifacts;
- canonical artifact identity, Ed25519 verification, and bundle hash validation;
- SQLite catalog, FTS search, publication queue, control-event history, and hash-chained audit log;
- manual/offline bundle replication plus an optional libtorrent backend boundary;
- scoped AI-agent service with proposal-only contribution behavior and optional MCP adapter;
- capability-first zone-metrics input normalization;
- transparent multi-zone room-state estimation heuristics;
- safety-first DJ-craft policy baseline;
- resource governor protecting live DJ/audio workloads;
- guarded playback adapter boundary, a simulated adapter, and a minimal official VirtualDJ Network Control HTTP client;
- robust coordinatewise-median prototype aggregation for small federated model updates;
- delayed reward calculation and local control-event history;
- license audit and approximate first-party-code ratio gates.

## Explicitly not implemented yet

- full ONVIF/Frigate/ModelPipe production ingestion (basic RTSP/OpenCV motion input exists);
- Wi-Fi sensing;
- production persistent BitTorrent seeding daemon, BEP44 catalog heads, peer-cache recovery, and bandwidth governance;
- production federated validation, secure aggregation, rollback, and trust policy;
- real VirtualDJ/Mixxx semantic music-control mappings;
- full operator dashboard UI (a minimal local API exists);
- lighting, POS, sound-level, and environmental integrations;
- causal/experiment validation and venue calibration workflows.

Do not connect this prototype to a live crowd or playback system without further implementation, testing, legal review, privacy review, and operator-controlled deployment.

## Development

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev,mcp,perception,mqtt,api,torrent]'
uv lock
uv run pytest
uv run ruff check src tests scripts
uv run python scripts/license_audit.py
uv run python scripts/first_party_ratio.py
uv run python scripts/offline_demo.py
uv run python scripts/control_demo.py
```

Useful commands:

```bash
uv run roompulse keygen
uv run roompulse publish-sample --secret <secret-key>
uv run roompulse search aggregate
uv run roompulse export <artifact-id> ./bundles
uv run roompulse import-bundle ./bundles/<bundle> --trusted-key <publisher-public-key>
uv run roompulse serve-mcp --agent-scope public-read
```

The default network posture is strict-serverless. Manual export/import is the always-available degraded synchronization mode; libtorrent integration is isolated behind an optional backend interface.

## Safety/privacy posture

Publish only public-anonymized signed artifacts. Raw media, identity-bearing fields, persistent device identifiers, exact timestamps, precise location, floor plans, POS/customer data, and executable peer payloads are blocked by the deterministic privacy gate. The gate is necessary but not sufficient: anonymity, privacy-unit correctness, differential privacy, consent, music licensing, and local law still require independent review.

AI agents are untrusted helpers. They can inspect public artifacts and submit signed proposals only when explicitly scoped; they cannot bypass publication, safety, autonomy, or human-confirmation gates.
