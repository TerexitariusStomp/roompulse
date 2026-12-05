#!/usr/bin/env python3
"""Approximate first-party deployed-source and physical-repository line ratios.

This is a fast local gate, not a replacement for `scc`/`tokei` release measurement. The
deployed estimate counts Python sources installed in the active environment. The physical
ratio counts source files present in this repository excluding virtualenv/build artifacts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_PARTY = ROOT / "src" / "roompulse_core"
SOURCE_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".rs", ".go", ".c", ".cc", ".cpp", ".h", ".hpp"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", "dist", "build", "var"}


def count_lines(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for file in path.rglob("*"):
        if not file.is_file() or file.suffix not in SOURCE_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in file.parts):
            continue
        try:
            total += sum(1 for line in file.read_text(errors="ignore").splitlines() if line.strip())
        except OSError:
            pass
    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site-packages", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    site = args.site_packages
    if site is None:
        site = ROOT / ".venv" / "lib" / "python3.12" / "site-packages"
    first = count_lines(FIRST_PARTY)
    installed = count_lines(site)
    physical = count_lines(ROOT / "src") + count_lines(ROOT / "scripts") + count_lines(ROOT / "tests")
    deployed_ratio = first / max(first + installed, 1)
    physical_ratio = first / max(physical, 1)
    result = {
        "first_party_nonblank_lines": first,
        "estimated_deployed_dependency_nonblank_lines": installed,
        "physical_repository_nonblank_lines": physical,
        "estimated_deployed_source_ratio": deployed_ratio,
        "physical_repository_ratio": physical_ratio,
        "deployed_source_ratio_below_5_percent": deployed_ratio < 0.05,
        "measurement_warning": "approximate nonblank-line gate; use scc/tokei plus SBOM for release",
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"first-party lines: {first}")
        print(f"estimated deployed-source ratio: {deployed_ratio:.4%}")
        print(f"physical-repository ratio: {physical_ratio:.4%}")
        print(result["measurement_warning"])
    return 0 if deployed_ratio < 0.05 else 1


if __name__ == "__main__":
    sys.exit(main())
