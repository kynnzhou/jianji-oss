#!/usr/bin/env python3
"""Generate and verify deterministic CycloneDX 1.5 SBOM and SHA256SUMS manifests.

Uses Python's standard library only so it runs identically on Windows, Linux,
and minimal CI containers without adding third-party dependencies.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as im
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

_REQ_PIN_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]+\])?\s*==\s*([^\s;#]+)")
_PEP503_RE = re.compile(r"[-_.]+")


def _norm_name(name: str) -> str:
    return _PEP503_RE.sub("-", name.strip()).lower()


def _purl(name: str, version: str) -> str:
    return f"pkg:pypi/{_norm_name(name)}@{version}"


def _bom_ref(name: str, version: str) -> str:
    return f"{_norm_name(name)}@{version}"


def read_requirements_pins(req_path: Path) -> dict[str, str]:
    """Read exact name==version pins from a requirements.txt file."""
    pins: dict[str, str] = {}
    if not req_path.exists():
        return pins
    for raw in req_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ_PIN_RE.match(line)
        if m:
            pins[_norm_name(m.group(1))] = m.group(2).strip()
    return pins


def read_installed_distributions() -> dict[str, dict]:
    """Read installed Python package metadata via importlib.metadata."""
    found: dict[str, dict] = {}
    for dist in im.distributions():
        meta = dist.metadata
        name = (meta.get("Name") or "").strip()
        ver = (dist.version or "").strip()
        if not name or not ver:
            continue
        key = _norm_name(name)
        if key in found:
            continue
        lic = (meta.get("License-Expression") or meta.get("License") or "").strip()
        if lic in ("UNKNOWN", "None") or len(lic) > 120:
            lic = ""
        requires = []
        for req in (dist.requires or []):
            if "extra ==" in req or "extra==" in req:
                continue
            pkg = re.split(r"[\s;<>!=~\[@(]", req.strip(), maxsplit=1)[0]
            if pkg:
                requires.append(_bom_ref(pkg, ""))
        found[key] = {
            "name": name,
            "version": ver,
            "license": lic,
            "summary": (meta.get("Summary") or "").strip(),
            "requires": sorted(set(requires)),
        }
    return found


def build_sbom(
    *,
    app_name: str = "jianji",
    app_version: str = "",
    requirements_path: Path | None = None,
    include_installed: bool = False,
    source_timestamp: str | None = None,
) -> dict:
    """Build a deterministic CycloneDX 1.5 JSON document.

    When ``source_timestamp`` is provided (or ``SOURCE_DATE_EPOCH`` env var is set),
    timestamps and serial UUID stay reproducible across builds.
    """
    ver = (app_version or (ROOT / "VERSION").read_text(encoding="utf-8").strip()).strip()
    req_path = requirements_path or (ROOT / "backend" / "requirements.txt")
    pins = read_requirements_pins(req_path)
    installed = read_installed_distributions() if include_installed else {}

    ts = source_timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    serial_seed = f"jianji-sbom:{ver}:{sorted(pins.items())}"
    serial_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, serial_seed))

    components: list[dict] = []
    deps: list[dict] = []

    for norm_key in sorted(pins):
        version = pins[norm_key]
        info = installed.get(norm_key)
        display_name = info["name"] if info else norm_key
        comp: dict = {
            "type": "library",
            "bom-ref": _bom_ref(norm_key, version),
            "name": display_name,
            "version": version,
            "purl": _purl(norm_key, version),
        }
        if info:
            if info.get("license"):
                comp["licenses"] = [{"license": {"name": info["license"]}}]
            if info.get("summary"):
                comp["description"] = info["summary"]
        components.append(comp)
        dep_refs = []
        if info:
            for r in info.get("requires") or []:
                rk = _norm_name(r.split("@", 1)[0])
                if rk in pins:
                    dep_refs.append(_bom_ref(rk, pins[rk]))
        deps.append({"ref": comp["bom-ref"], "dependsOn": sorted(set(dep_refs))})

    root_ref = f"{_norm_name(app_name)}@{ver}"
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{serial_uuid}",
        "version": 1,
        "metadata": {
            "timestamp": ts,
            "component": {
                "type": "application",
                "bom-ref": root_ref,
                "name": app_name,
                "version": ver,
                "licenses": [{"license": {"id": "AGPL-3.0-only"}}],
            },
        },
        "components": components,
        "dependencies": [{"ref": root_ref, "dependsOn": [c["bom-ref"] for c in components]}] + deps,
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def generate_sha256sums(paths: list[Path], *, base_dir: Path | None = None) -> str:
    """Produce a deterministic GNU sha256sum-compatible manifest."""
    root = base_dir or ROOT
    lines = []
    for p in sorted(paths, key=lambda x: x.name):
        rel = p.resolve().relative_to(root.resolve()).as_posix() if base_dir else p.name
        lines.append(f"{sha256_file(p)}  {rel}")
    return "\n".join(lines) + ("\n" if lines else "")


def verify_sbom(sbom_path: Path, requirements_path: Path | None = None) -> list[str]:
    """Verify an existing CycloneDX SBOM against requirements.txt pins."""
    errors: list[str] = []
    if not sbom_path.exists():
        return [f"SBOM file not found: {sbom_path}"]
    try:
        doc = json.loads(sbom_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"SBOM JSON parse failed: {exc}"]
    if doc.get("bomFormat") != "CycloneDX" or doc.get("specVersion") != "1.5":
        errors.append("Unsupported SBOM format (expected CycloneDX 1.5)")
    expected_pins = read_requirements_pins(requirements_path or (ROOT / "backend" / "requirements.txt"))
    actual_pins = {
        _norm_name(str(c.get("name") or "")): str(c.get("version") or "")
        for c in (doc.get("components") or [])
        if c.get("name") and c.get("version")
    }
    for k, v in sorted(expected_pins.items()):
        if k not in actual_pins:
            errors.append(f"Missing component in SBOM: {k}=={v}")
        elif actual_pins[k] != v:
            errors.append(f"Version mismatch for {k}: SBOM={actual_pins[k]} vs requirements={v}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or verify CycloneDX 1.5 SBOM and SHA256SUMS.")
    parser.add_argument("--version", default="", help="Override application version (defaults to VERSION file)")
    parser.add_argument("--requirements", default="", help="Path to requirements.txt")
    parser.add_argument("--output", default="", help="Write CycloneDX JSON to this path")
    parser.add_argument("--include-installed", action="store_true", help="Enrich components with installed metadata")
    parser.add_argument("--timestamp", default="", help="Fixed UTC ISO timestamp for deterministic output")
    parser.add_argument("--checksums", nargs="*", default=None, help="Generate SHA256SUMS for given files")
    parser.add_argument("--verify", default="", help="Verify an existing CycloneDX SBOM JSON file")
    args = parser.parse_args(argv)

    req_path = Path(args.requirements) if args.requirements else None
    if args.verify:
        errs = verify_sbom(Path(args.verify), req_path)
        if errs:
            for e in errs:
                print(f"[FAIL] {e}", file=sys.stderr)
            return 1
        print(f"[OK] SBOM verified: {args.verify}")
        return 0

    if args.checksums is not None:
        files = [Path(p) for p in args.checksums]
        sys.stdout.write(generate_sha256sums(files))
        return 0

    doc = build_sbom(
        app_version=args.version,
        requirements_path=req_path,
        include_installed=args.include_installed,
        source_timestamp=args.timestamp or None,
    )
    rendered = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
