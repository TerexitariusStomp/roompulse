# Security policy

RoomPulse is a privacy-preserving control-plane prototype. Security and privacy issues should be treated as sensitive, especially issues involving artifact signing, revocation authority, privacy-gate bypasses, operator API authentication, playback/lighting execution, or raw sensor data exposure.

## Reporting

Do not include exploit details, secrets, raw venue data, customer data, or personally identifying information in public issues. Report suspected vulnerabilities through the private security channel configured for this repository or directly to the operating maintainer until such a channel is published.

## Trust model

- Artifact publisher keys, validator keys, revoker keys, and operator tokens are separate authorities.
- AI agents are untrusted proposal/validation helpers and must never receive control authority.
- Public artifacts must contain public-anonymized aggregate data only.
- Playback and lighting adapters must fail closed, remain dry-run by default, and require explicit operator-validated mappings before execution.
- The local SQLite store, control-event history, token files, and secret keys are private local state and must remain owner-readable only.

## Operational minimums

- Use the strict YAML node configuration; unknown or constraint-weakening keys are rejected.
- Do not bind the API outside loopback without both bearer authentication and TLS.
- Keep secret/operator token files at mode `0600` or stricter.
- Run `scripts/release_check.py` before deployment or release.
