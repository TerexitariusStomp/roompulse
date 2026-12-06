# RoomPulse prototype operations runbook

This runbook is for local prototype operation. It is not a production commissioning checklist.

## Startup

1. Install the development environment using the commands in `README.md`.
2. Initialize or select a catalog store. The default is `var/roompulse/catalog.sqlite3`.
3. Start the local dashboard:

   ```bash
   uv run roompulse serve-api --allow-unauthenticated-loopback --host 127.0.0.1 --port 8787
   ```

4. Open `http://127.0.0.1:8787/` and confirm the audit chain reports `Chain verified`.

The dashboard control button is simulation-only. For production pilots, use `generate-operator-token --out` and `--operator-token-file`; non-loopback binding also requires TLS certificate/key files. Real playback and lighting adapters remain dry-run unless explicitly configured in code/deployment policy.

## Artifact replication

Manual replication is the baseline and must always work:

1. Publish or ingest a signed artifact on node A.
2. Export it with `uv run roompulse export <artifact-id> ./bundles`.
3. Copy the bundle to node B by any operator-approved medium.
4. Import it with `uv run roompulse import-bundle <bundle> --trusted-key <publisher-public-key>`.
5. Confirm the receiving node catalog contains the artifact and the audit chain verifies.

Optional torrent replication is additional, not required. Keep bandwidth caps low on audio/control hosts and pause seeding during live performance resource pressure.

## Trust and rollback

- Treat publisher keys, validator keys, and revoker keys as separate authorities.
- Do not make every accepted publisher a revoker.
- Revocations are honored when signed by the target artifact publisher or an explicitly trusted revoker.
- Replaying a revoked artifact does not erase the revocation; ingestion rechecks stored revocation artifacts.
- Revoked artifacts must not be queued for publication.

## Sensing boundaries

Adapters may consume venue-local camera/NVR/analytics events, Wi-Fi aggregate features, sound pressure levels, environmental measurements, and POS pressure. They must emit only zone-level aggregates into the control plane.

Never wire raw frames, clips, face embeddings, track IDs, device identifiers, payment/customer identifiers, precise transaction times, raw audio, precise location, or floor plans into artifacts or peer payloads.

## Calibration workflow

1. Collect aggregate manual occupancy counts and simultaneous sensor occupancy counts per zone.
2. Store them locally as JSON using the schema shown in `README.md`.
3. Run `uv run roompulse calibrate observations.json`.
4. Review scale, capacity, confidence scale, and sample counts before applying a profile.
5. Re-fit after room layout, camera angle, sensor placement, or crowd-capacity changes.

## Experiment workflow

1. Define treatment/control assignment over aggregate section/time windows, never people.
2. Keep baseline and follow-up observations local.
3. Run `uv run roompulse experiment-summary observations.json`.
4. Treat results as evidence only. Small samples, weak section balance, or crossing confidence intervals are inconclusive.
5. Publish only aggregate validation attestations; do not publish unit keys or raw observations.

## Incident response

1. Put playback and lighting integrations back into dry-run or disable execution.
2. Record local audit evidence.
3. Revoke bad artifacts using an authorized publisher/revoker key.
4. Stop seed daemon processes if network or host pressure is implicated.
5. Verify `uv run roompulse audit` and `/audit/verify` before resuming experiments.

## Continuous guarded control

`control-daemon` reads aggregate zone metrics from one or more JSON/MQTT sources, fuses them, records every control event locally, and applies the guarded policy loop. Without explicit playback and lighting mappings it uses the simulated playback adapter and therefore does not control venue equipment.

Example one-shot commissioning check:

```bash
roompulse --config /etc/roompulse/node.yaml control-daemon   --metrics-json /var/lib/roompulse/zone-metrics.json   --iterations 1 --interval 1
```

For live pilots, provide explicit venue-validated mapping files such as `--virtualdj-mapping`, `--mixxx-mapping`, and `--lighting-mapping`. Those mappings remain dry-run unless their own `dry_run` field is deliberately set false after testing. Source outages fail closed: an iteration with no valid zone metrics is skipped and audited. JSON metrics inputs must be fresh (`--max-input-age`, default 30 seconds), and non-maintain playback commands are rate-limited (`--playback-command-cooldown`, default 30 seconds) as a first safety layer. These controls do not replace venue-tested emergency stops or operator override.

## Federated model validation and adoption

Model aggregation is quorum-gated. Configure separate publisher, validator, and revoker keys in `trust:` before relying on it:

```yaml
trust:
  accepted_signers: ["publisher-public-key"]
  accepted_validators: ["validator-public-key"]
  trusted_revokers: ["revoker-public-key"]
  validator_quorum: 1
  max_artifact_age_hours: 720
```

Validators can publish aggregate-only attestations without exposing raw local observations:

```bash
roompulse --config node.yaml publish-validation <model-artifact-id>   --result pass --metrics-json aggregate-validation-metrics.json   --secret-file validator.key
roompulse --config node.yaml aggregate-models --include-rejected
```

Only validated model artifacts with trusted publisher signatures, sufficient accepted-validator quorum, no trusted revocation, and acceptable age are adopted. Rejection reasons can be inspected with `--include-rejected`.

## Emergency-stop interlock

RoomPulse now has a persistent software interlock shared by the operator API/dashboard and `control-daemon`:

```bash
roompulse --config node.yaml emergency-stop
roompulse --config node.yaml release-emergency-stop
```

When engaged, guarded playback and lighting execution paths fail closed and subsequent control events record `emergency_stop: true`. This is a software control-plane interlock only: it does not remove power, silence already-playing media, blackout fixtures, or replace a venue-tested physical emergency stop, DJ/operator override, or lighting-safety procedure. Those physical controls must be commissioned independently.
