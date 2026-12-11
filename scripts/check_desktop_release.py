"""Validate the version identity of a Windows desktop release."""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from pathlib import Path

_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-beta\.([1-9][0-9]*))?\Z")


def check_release(tag: str, project_version: str, desktop_version: str) -> None:
    match = _TAG.fullmatch(tag)
    if match is None:
        raise ValueError("Invalid release version tag")
    base = ".".join(match.group(index) for index in (1, 2, 3))
    beta = match.group(4)
    expected_project = base if beta is None else f"{base}b{beta}"
    expected_desktop = base if beta is None else f"{base}-beta.{beta}"
    if project_version != expected_project or desktop_version != expected_desktop:
        raise ValueError("Mismatched release version metadata")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root: Path = args.root
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    desktop = json.loads((root / "desktop/package.json").read_text(encoding="utf-8"))
    renderer = json.loads((root / "desktop/ui/package.json").read_text(encoding="utf-8"))
    check_release(args.tag, project["project"]["version"], desktop["version"])
    check_release(args.tag, project["project"]["version"], renderer["version"])
    print(f"Release version verified: {args.tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
