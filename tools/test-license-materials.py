"""Check collected legal materials and packaging wiring; not a legal/SBOM audit."""
import argparse
import ast
import hashlib
import json
from pathlib import Path


LOCKFILES = (
    "backend/requirements-locked.txt",
    "package-lock.json",
    "mobile/pubspec.lock",
)


def digest(path, normalize_newlines=False):
    data = path.read_bytes()
    if normalize_newlines:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def check(root):
    root = root.resolve()
    index = json.loads((root / "licenses/FILES-SHA256.json").read_text(encoding="utf-8"))
    entries = index["files"]
    indexed = {entry["path"] for entry in entries}
    assert len(indexed) == len(entries), "Duplicate legal material paths"
    actual = {
        path.relative_to(root).as_posix()
        for path in (root / "licenses").rglob("*")
        if path.is_file() and path.name != "FILES-SHA256.json"
    }
    assert indexed == actual, f"Legal material inventory differs: {indexed ^ actual}"
    for entry in entries:
        path = (root / entry["path"]).resolve()
        assert path.is_relative_to(root / "licenses"), "Legal material path escapes licenses/"
        assert digest(path) == entry["sha256"], f"Legal material changed: {entry['path']}"
        assert path.stat().st_size == entry["bytes"], f"Legal material size differs: {entry['path']}"
    assert set(index["lockfiles"]) == set(LOCKFILES), "Missing dependency lock fingerprints"
    for name in LOCKFILES:
        # Dependency meaning is unchanged by a CRLF/LF checkout conversion.
        assert digest(root / name, normalize_newlines=True) == index["lockfiles"][name], f"Dependency lock changed: {name}"

    python = json.loads((root / "licenses/python/PYTHON-SOURCES.json").read_text(encoding="utf-8"))
    locked = (root / LOCKFILES[0]).read_text(encoding="utf-8")
    for package in python["packages"]:
        assert f"{package['locked_name']}=={package['version']}" in locked, package["name"]
        assert package["source_license_files"], f"Missing Python license: {package['name']}"
        for license_file in package["source_license_files"]:
            name = license_file["path"]
            assert name in indexed, f"Unindexed Python license: {name}"
            assert digest(root / name) == license_file["sha256"], name

    android = json.loads((root / "licenses/android/SOURCES.json").read_text(encoding="utf-8"))
    assert android["scope"]["lockfile_sha256"] == digest(root / LOCKFILES[2], normalize_newlines=True)
    packages = android["packages"]
    assert len(packages) == android["scope"]["hosted_package_count"]
    assert len({package["name"] for package in packages}) == len(packages)
    for package in packages:
        assert package["licenses"], f"Missing Android license: {package['name']}"
        for license_file in package["licenses"]:
            name = license_file["output_path"]
            assert name in indexed, f"Unindexed Android license: {name}"
            assert digest(root / name) == license_file["sha256"], name

    attributes = (root / ".gitattributes").read_text(encoding="utf-8-sig").splitlines()
    assert "licenses/** -text" in attributes, "Git must preserve legal material bytes"

    spec = ast.parse((root / "backend/jianji.spec").read_text(encoding="utf-8-sig"))
    analysis = next(node for node in ast.walk(spec) if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id == "Analysis")
    datas = ast.literal_eval(next(item.value for item in analysis.keywords if item.arg == "datas"))
    for item in [("../LICENSE", "."), ("../THIRD-PARTY-NOTICES.md", "."), ("../licenses", "licenses")]:
        assert item in datas, f"Windows packaging omits: {item}"

    docker = (root / "Dockerfile").read_text(encoding="utf-8-sig")
    for line in ["COPY LICENSE THIRD-PARTY-NOTICES.md /opt/jianji/", "COPY licenses/ /opt/jianji/licenses/"]:
        assert line in docker.splitlines(), f"Docker packaging omits: {line}"
    ignored = (root / ".dockerignore").read_text(encoding="utf-8-sig").splitlines()
    for name in ["LICENSE", "THIRD-PARTY-NOTICES.md", "licenses"]:
        assert name not in ignored and f"/{name}" not in ignored, f"Docker excludes: {name}"

    gradle = (root / "mobile/android/app/build.gradle.kts").read_text(encoding="utf-8-sig")
    for statement in [
        'val syncLegalNotices by tasks.registering(Sync::class)',
        'from(rootProject.file("../../LICENSE"))',
        'from(rootProject.file("../../THIRD-PARTY-NOTICES.md"))',
        'from(rootProject.file("../../licenses")) { into("licenses") }',
        'into(layout.buildDirectory.dir("generated/legalAssets/legal"))',
        'tasks.named("preBuild")',
        'dependsOn(syncLegalNotices)',
        'sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("generated/legalAssets").get().asFile)',
    ]:
        assert statement in gradle, f"Android packaging omits: {statement}"
    print(f"LICENSE_MATERIALS_OK: {len(entries)} files; {len(python['packages'])} Python packages; "
          f"{len(packages)} hosted Dart packages; three packaging entry points")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    check(parser.parse_args().root)
