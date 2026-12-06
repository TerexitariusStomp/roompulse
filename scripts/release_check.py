#!/usr/bin/env python3
"""Run RoomPulse release verification gates and build artifacts."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], cwd: Path = ROOT) -> None:
    print("+", " ".join(command))
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True, check=False)
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if result.returncode:
        raise SystemExit(result.returncode)


def verify_wheel(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    required = {
        "roompulse_core/static/dashboard.html",
        "roompulse_core/static/dashboard.css",
        "roompulse_core/static/dashboard.js",
    }
    missing = [name for name in required if not any(item.endswith(name) for item in names)]
    if missing:
        raise SystemExit(f"wheel is missing required operator assets: {missing}")
    print(f"wheel assets verified: {wheel}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-wheel", action="store_true")
    args = parser.parse_args()
    python = sys.executable
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv is required for lockfile verification and isolated release wheel builds")
    run([uv, "lock", "--check"])
    run([python, "-m", "pytest", "-q"])
    run([python, "-m", "ruff", "check", "src", "tests", "scripts"])
    run([python, "scripts/license_audit.py"])
    run([python, "scripts/first_party_ratio.py"])
    run([python, "scripts/offline_demo.py"])
    run([python, "scripts/control_demo.py"])
    run([python, "scripts/sbom.py", "dist/roompulse-sbom.json"])
    if not args.skip_wheel:
        with tempfile.TemporaryDirectory(prefix="roompulse-release-") as temp:
            run([uv, "build", "--wheel", "--out-dir", temp])
            wheels = sorted(Path(temp).glob("*.whl"))
            if len(wheels) != 1:
                raise SystemExit("expected exactly one release wheel")
            verify_wheel(wheels[0])
    print("release verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
