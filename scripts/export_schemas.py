#!/usr/bin/env python3
"""Export JSON schemas for external validators and agent clients."""

from __future__ import annotations

import json
from pathlib import Path

from roompulse_core.artifacts import SignedArtifact

out = Path(__file__).resolve().parents[1] / "schemas"
out.mkdir(exist_ok=True)
path = out / "signed-artifact.schema.json"
path.write_text(json.dumps(SignedArtifact.model_json_schema(), indent=2, sort_keys=True))
print(path)
