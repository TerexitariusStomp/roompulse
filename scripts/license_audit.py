#!/usr/bin/env python3
"""Small first-line license audit for the active Python environment.

This does not replace ScanCode/Syft legal review. It catches obvious noncommercial or
unknown high-risk dependency licenses early and emits machine-readable inventory data.
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import metadata

FORBIDDEN = ("noncommercial", "non-commercial", "cc-by-nc", "polyform", "research only")


def licenses() -> list[dict[str, str]]:
    rows = []
    for dist in metadata.distributions():
        name = dist.metadata.get("Name", "unknown")
        version = dist.version
        license_text = (
            dist.metadata.get("License-Expression", "")
            or dist.metadata.get("License", "")
            or ""
        )
        classifiers = dist.metadata.get_all("Classifier") or []
        license_classifiers = ";".join(c for c in classifiers if c.startswith("License"))
        combined = f"{license_text} {license_classifiers}".strip()
        rows.append(
            {
                "name": name,
                "version": version,
                "license": combined or "UNKNOWN",
            }
        )
    return sorted(rows, key=lambda row: row["name"].lower())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    rows = licenses()
    bad = [
        row
        for row in rows
        if any(term in row["license"].lower() for term in FORBIDDEN)
    ]
    unknown = [row for row in rows if row["license"] == "UNKNOWN"]
    if args.json:
        print(json.dumps({"dependencies": rows, "forbidden": bad, "unknown": unknown}, indent=2))
    else:
        print(f"dependencies={len(rows)} forbidden={len(bad)} unknown-license={len(unknown)}")
        for row in bad:
            print(f"FORBIDDEN {row['name']}=={row['version']}: {row['license']}")
        for row in unknown:
            print(f"UNKNOWN {row['name']}=={row['version']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
