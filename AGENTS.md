# RoomPulse development notes

## Verification

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev,mcp,perception,mqtt,api,torrent]'
.venv/bin/pytest -q
.venv/bin/ruff check src tests scripts
.venv/bin/python scripts/license_audit.py
.venv/bin/python scripts/first_party_ratio.py
.venv/bin/python scripts/offline_demo.py
```

## Constraints

- RoomPulse is AGPL-3.0-or-later.
- Strict-serverless posture: no required central server, tracker, cloud bucket, relay, or hosted update service.
- Publish public-anonymized signed artifacts only. Raw media, exact identifiers, precise location/time, floor plans, POS/customer data, persistent device IDs, and executable peer payloads are forbidden.
- Agents are untrusted proposal/validation helpers, never control authorities.
- Keep first-party runtime code small; run `scripts/first_party_ratio.py` before release.
