"""Emit exact installed dependency pins for a strict, non-resolving advisory audit.

The upstream torch project publishes CPU wheels with a +cpu local version
label. The public advisory database indexes the base upstream release. Audit
that release without installing/replacing the CPU wheel or ignoring torch.
This checks upstream Python-package advisories, not a binary-image CVE scan.
"""
from __future__ import annotations

import json
import re
import sys


def audit_pins(packages: list[dict[str, str]]) -> list[str]:
    pins: dict[str, str] = {}
    for package in packages:
        name = re.sub(r"[-_.]+", "-", package["name"]).lower()
        version = package["version"]
        if name == "torch" and version.endswith("+cpu"):
            version = version.removesuffix("+cpu")
        # Do not silently map CUDA or unknown vendor-specific releases.
        if name == "torch" and "+" in version:
            raise ValueError(f"Unexpected torch build variant: {version}")
        if name in pins:
            raise ValueError(f"Duplicate installed package: {name}")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or not re.fullmatch(
            r"[A-Za-z0-9.!+_-]+", version
        ):
            raise ValueError("Invalid installed package name/version")
        pins[name] = version
    if "torch" not in pins:
        raise ValueError("CPU torch is missing from the audited environment")
    return [f"{name}=={version}" for name, version in sorted(pins.items())]


if __name__ == "__main__":
    print("\n".join(audit_pins(json.load(sys.stdin))))
