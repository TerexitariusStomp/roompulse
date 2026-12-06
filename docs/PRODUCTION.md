# Production readiness checklist

RoomPulse can be hardened for careful venue pilots, but production use remains operator-controlled and venue-specific. This checklist is the minimum before connecting real sensing, playback, lighting, POS, or crowd-impacting automation.

## Build and supply chain

- [ ] Create the deployment environment with locked dependencies, for example `uv sync --locked --extra mcp --extra perception --extra mqtt --extra api --extra torrent`, or an equivalent controlled artifact-installation process.
- [ ] Run `scripts/release_check.py`; all tests, lint, license gates, offline demos, SBOM generation, and wheel asset verification must pass.
- [ ] Review `dist/roompulse-sbom.json` and dependency versions against the venue's vulnerability-management process.
- [ ] Pin deployment artifacts and keep installation media/read-only code separate from writable node state.

## Node configuration

- [ ] Copy `deploy/node.example.yaml` for systemd deployments (or `configs/node.example.yaml` for local development) and fill in real trust keys, DHT nodes, API settings, and resource budgets.
- [ ] Keep `strict_serverless: true` and `publication_default: public-anonymized-only` unchanged.
- [ ] Use separate accepted signer, validator, and revoker keys. Do not make all publishers revokers. Configure `accepted_validators`, `validator_quorum`, and a venue-appropriate `max_artifact_age_hours` before adopting federated model updates.
- [ ] Put signing secrets and operator tokens in owner-only `0600` files. Prefer `--secret-file` over shell arguments.

## Operator API

- [ ] Use an operator bearer token even on loopback unless unauthenticated loopback is explicitly accepted for local development.
- [ ] For any non-loopback binding, use bearer authentication and TLS certificate/key files. Terminating TLS in a hardened local reverse proxy is acceptable if the upstream remains loopback-only.
- [ ] Confirm security headers, external dashboard assets, request-size limits, and rate limits remain enabled.
- [ ] Use the systemd hardening template in `deploy/roompulse-api.service` as a starting point and review it locally. The deployment example expects writable state under `/var/lib/roompulse`.
- [ ] Scrape the authenticated `/metrics` endpoint from an operator-local monitoring path; do not expose it publicly.

## Privacy and sensing

- [ ] Test every camera/NVR/analytics adapter with venue-realistic fixtures before live use.
- [ ] Verify no raw frames, clips, snapshots, face data, embeddings, track IDs, persistent device IDs, exact timestamps, precise location, floor plans, customer data, payment data, or raw audio enter artifacts.
- [ ] Calibrate occupancy and confidence per zone with enough manual aggregate samples.
- [ ] Treat Wi-Fi sensing confidence as lower than camera confidence unless independently validated.

## Control authority and safety

- [ ] Keep playback and lighting mappings dry-run until venue-specific commands, OSC addresses, transition timings, intensity bounds, and deny/allow rules are validated.
- [ ] Test operator override, network failure, adapter failure, host-resource saturation, source-outage behavior, software emergency-stop persistence/release, and physical emergency-stop behavior. The software interlock is not a substitute for physical power/audio/lighting cutoff controls.
- [ ] If continuous control is enabled, run `control-daemon` only with venue-validated aggregate metrics sources and explicit semantic playback/lighting mappings. Default simulated playback does not control real equipment.
- [ ] Confirm critical resource mode blocks both playback and lighting execution.
- [ ] Keep AI agents in proposal/validation scopes only.

## Distribution and evidence

- [ ] Process publication queues with `process-queue`; inspect failed queue entries before retrying.
- [ ] Take consistent owner-only SQLite backups with `roompulse backup-store <new-backup-path>` before upgrades or incident response; backup destinations must not already exist.
- [ ] Verify bundle hashes on receiving nodes and audit-chain integrity after imports.
- [ ] Use explicit DHT/bootstrap nodes. Measure connectivity realistically; do not assume Internet DHT availability in isolated venue networks.
- [ ] Treat experiment summaries as evidence, not proof of causality. Do not publish local unit keys or raw observations.

## Legal and venue readiness

- [ ] Complete privacy, consent/signage, labor, accessibility, lighting-safety, music-licensing, security, and local legal review.
- [ ] Run a limited pilot with human override before any broader deployment.
- [ ] Document rollback and incident-response ownership before live operation.
