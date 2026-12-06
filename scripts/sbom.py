#!/usr/bin/env python3
"""Generate a minimal CycloneDX SBOM for the active Python environment."""

from __future__ import annotations

import argparse
import json
import uuid
from importlib import metadata
from pathlib import Path


def component_name(name: str) -> str:
    return name.lower().replace("_", "-")


def generate_sbom() -> dict:
    distributions = sorted(
        metadata.distributions(),
        key=lambda dist: (dist.metadata.get("Name") or dist.metadata["Name"]).lower(),
    )
    components = []
    for dist in distributions:
        name = dist.metadata.get("Name") or dist.metadata["Name"]
        version = dist.version
        normalized = component_name(name)
        components.append(
            {
                "type": "library",
                "bom-ref": f"pkg:pypi/{normalized}@{version}",
                "name": name,
                "version": version,
                "purl": f"pkg:pypi/{normalized}@{version}",
                "scope": "required",
            }
        )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "bom-ref": "pkg:pypi/roompulse-core",
                "name": "roompulse-core",
                "version": "0.1.0",
            }
        },
        "components": components,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", nargs="?", default="dist/roompulse-sbom.json")
    args = parser.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(generate_sbom(), indent=2, sort_keys=True) + "\n")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
