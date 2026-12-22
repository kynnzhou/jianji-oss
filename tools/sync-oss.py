#!/usr/bin/env python3
"""Sync a clean, history-free snapshot of JianJi into the public open-source repo (kynnzhou/jianji-oss).

Dry-run by default (prints diff summary and runs secret-leak checks without modifying target).
Pass --apply to sync files into --target (preserving target's .git/, AGPL-3.0-only LICENSE,
licenses/ archive, OSS CI workflows, and OSS legal bundling configs).
Pass --commit / --push explicitly when you also want to commit and push to the target repo's remote.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Top-level files/dirs eligible for syncing into the public OSS repo (LICENSE & OSS-owned files are preserved on target).
ROOT_ALLOW_FILES = {
    ".dockerignore",
    "CONTRIBUTING.md",
    "RELEASE-NOTES.md",
    "SECURITY.md",
    "VERSION",
    "compose.yaml",
    "jianji-installer.iss",
    "package-lock.json",
    "package.json",
    "release.ps1",
    "restart.bat",
    "update-signing.public.key",
    "watchdog.py",
    "停止简记.bat",
    "启动简记.bat",
}

ROOT_ALLOW_DIRS = {
    "assets",
    "backend",
    "clipper",
    "deploy",
    "docs",
    "frontend",
    "mobile",
    "packaging",
    "tests",
    "tools",
}

# Files maintained independently in the public OSS repo (preserved on target, not overwritten from private dev repo).
PRESERVE_TARGET_FILES = {
    ".gitattributes",
    ".gitignore",
    "LICENSE",
    "README.md",
    "THIRD-PARTY-NOTICES.md",
    "Dockerfile",
    "backend/jianji.spec",
    "mobile/android/app/build.gradle.kts",
    "tests/release/image.test.ps1",
    "tools/test-license-materials.py",
}

# Target prefixes owned by the OSS repo (legal archive + OSS CI workflow + relocated test fixtures).
PRESERVE_TARGET_PREFIXES = (
    ".github/workflows/",
    "licenses/",
    "tests/fixtures/",
)

# Private dev-only docs / local machine helper scripts never published to the public OSS repo.
SKIP_SRC_SYNC_FILES = PRESERVE_TARGET_FILES | {
    "docs/android-ui-round36-bc.md",
    "docs/github-release-setup.md",
    "docs/release-readme-draft.md",
    "tools/backup-keystore.ps1",
    "tools/check-fcitx-ime.py",
    "tools/dump-ui-text.py",
    "tools/get-public-repo.py",
    "tools/watch-ci.py",
    "tools/test-release-tools.py",  # 自检里整跑 watch-ci.py（不发开源仓），发了在开源仓里跑不起来
}
SKIP_SRC_SYNC_PREFIXES = (
    ".github/workflows/",
    "docs/audit-",
    "docs/market-research-",
    "docs/ui-audit-",
)

# Frontend tests whose fixture references point to design/ in private dev repo
# and tests/fixtures/ in the public OSS repo.
FIXTURE_PATH_REWRITES = {
    "tests/frontend/ai-admin-limits.test.cjs": [
        ("design/", "tests/fixtures/design/"),
        ("'design', 'round50-", "'tests', 'fixtures', 'design', 'round50-"),
    ],
    "tests/frontend/mcp-remote.test.cjs": [("design/", "tests/fixtures/design/")],
    "tests/frontend/mcp-safety.test.cjs": [("design/", "tests/fixtures/design/")],
    "tests/frontend/reading-preferences.test.cjs": [("../../design/round60-", "../fixtures/round60-")],
    "tests/frontend/reading-state.test.cjs": [("../../design/round60-", "../fixtures/round60-")],
}

EXCLUDE_DIR_NAMES = {
    ".git",
    ".build",
    ".dart_tool",
    ".gradle",
    ".idea",
    ".pytest_cache",
    ".venv",
    ".venv-build",
    "__pycache__",
    "build",
    "buildsymbols",
    "dist",
    "node_modules",
    "data",
    "backup",
    "attachments",
    "logs",
    "tmp",
}

EXCLUDE_FILE_NAMES = {
    ".DS_Store",
    "Thumbs.db",
    "config.yaml",
    "key.properties",
    "local.properties",
    "update-signing.key",
    ".env",
    ".env.local",
    ".flutter-plugins-dependencies",
    "GeneratedPluginRegistrant.java",
}

EXCLUDE_SUFFIXES = (
    ".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".sqlite",
    ".key", ".keystore", ".jks", ".p12", ".pfx", ".pem",
    ".exe", ".fpk", ".apk", ".aab", ".wav", ".log", ".iml",
)

SECRET_PATTERNS = [
    ("private-key-pem", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")),
    ("openai-or-api-key", re.compile(rb"\bsk-[A-Za-z0-9_-]{24,}\b")),
    ("github-pat", re.compile(rb"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github-fine-pat", re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{24,}\b")),
    ("jianji-live-pat", re.compile(rb"\bjk8_[A-Za-z0-9_-]{24,}\b")),
]


RUNTIME_DATA_DIRS = {"data", "backup", "attachments", "logs", "tmp"}


def _is_excluded(rel: Path) -> bool:
    parts = rel.parts
    for idx, p in enumerate(parts[:-1]):
        if p in EXCLUDE_DIR_NAMES or p.startswith(".venv") or p.startswith(".tmp-"):
            # Do not exclude source packages such as mobile/lib/data/
            if p in RUNTIME_DATA_DIRS and idx > 0 and parts[0] in ("mobile", "frontend", "tests", "docs"):
                continue
            return True
    name = parts[-1]
    if name == "update-signing.public.key":
        return False
    if name in EXCLUDE_FILE_NAMES or name.startswith(".env.") or name.startswith(".tmp-") or name.endswith(".keystore"):
        return True
    low = name.lower()
    return any(low.endswith(sfx) for sfx in EXCLUDE_SUFFIXES)


def _is_preserved_target(rel_posix: str) -> bool:
    return rel_posix in PRESERVE_TARGET_FILES or rel_posix.startswith(PRESERVE_TARGET_PREFIXES)


def _is_skipped_source(rel_posix: str) -> bool:
    return rel_posix in SKIP_SRC_SYNC_FILES or rel_posix.startswith(SKIP_SRC_SYNC_PREFIXES)


def _in_allowlist(rel_posix: str) -> bool:
    if rel_posix in ROOT_ALLOW_FILES:
        return True
    parts = rel_posix.split("/")
    return len(parts) > 1 and parts[0] in ROOT_ALLOW_DIRS


def collect_source_files(src_root: Path) -> dict[str, Path]:
    """Collect git-tracked source files eligible for syncing into the public OSS repo."""
    res = subprocess.run(
        ["git", "-C", str(src_root), "ls-files", "-z"],
        capture_output=True,
        check=True,
    )
    out: dict[str, Path] = {}
    for raw in res.stdout.split(b"\x00"):
        if not raw:
            continue
        rel = raw.decode("utf-8")
        if not _in_allowlist(rel) or _is_skipped_source(rel) or _is_excluded(Path(rel)):
            continue
        p = src_root / rel
        if p.is_file():
            out[rel] = p
    return out


def _render_sync_bytes(rel: str, path: Path) -> bytes:
    data = path.read_bytes()
    rules = FIXTURE_PATH_REWRITES.get(rel)
    if rules:
        text = data.decode("utf-8")
        for old, new in rules:
            text = text.replace(old, new)
        return text.encode("utf-8")
    return data


def scan_for_secrets(files: dict[str, Path]) -> list[tuple[str, str]]:
    hits: list[tuple[str, str]] = []
    for rel, path in sorted(files.items()):
        data = _render_sync_bytes(rel, path)
        if b"\x00" in data[:4096]:
            continue  # binary asset (fonts, icons, wheels)
        for label, pat in SECRET_PATTERNS:
            if pat.search(data):
                hits.append((rel, label))
    return hits


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def plan_sync(src_root: Path, dst_root: Path) -> tuple[list[str], list[str], list[str], dict[str, Path]]:
    src_files = collect_source_files(src_root)
    leaks = scan_for_secrets(src_files)
    if leaks:
        return [], [], [f"{r} ({rule})" for r, rule in leaks], src_files

    added: list[str] = []
    updated: list[str] = []
    removed: list[str] = []

    for rel, sp in sorted(src_files.items()):
        dp = dst_root / rel
        if not dp.exists():
            added.append(rel)
        elif _sha256_bytes(_render_sync_bytes(rel, sp)) != _sha256(dp):
            updated.append(rel)

    for dirpath, dirnames, filenames in os.walk(dst_root):
        rel_dir = Path(dirpath).relative_to(dst_root)
        dirnames[:] = sorted(dn for dn in dirnames if dn != ".git")
        for fn in sorted(filenames):
            rel = (rel_dir / fn).as_posix() if rel_dir != Path(".") else fn
            if _is_preserved_target(rel):
                continue
            if rel not in src_files:
                removed.append(rel)

    return added, updated, removed, src_files


def apply_sync(dst_root: Path, src_files: dict[str, Path], added: list[str], updated: list[str], removed: list[str]) -> None:
    for rel in removed:
        p = dst_root / rel
        if p.exists():
            p.unlink()
    for dirpath, dirnames, filenames in os.walk(dst_root, topdown=False):
        rel = Path(dirpath).relative_to(dst_root)
        if rel == Path(".") or ".git" in rel.parts:
            continue
        if not any(Path(dirpath).iterdir()):
            Path(dirpath).rmdir()
    for rel in sorted(set(added) | set(updated)):
        sp = src_files[rel]
        dp = dst_root / rel
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_bytes(_render_sync_bytes(rel, sp))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync clean snapshot to kynnzhou/jianji-oss (dry-run by default).")
    parser.add_argument("--source", default=str(ROOT), help="Source private repo root")
    parser.add_argument("--target", required=True, help="Local checkout path of kynnzhou/jianji-oss")
    parser.add_argument("--apply", action="store_true", help="Actually copy/remove files in target")
    parser.add_argument("--commit", default="", help="After --apply, git commit in target with this message")
    parser.add_argument("--push", action="store_true", help="After --commit, git push target main")
    args = parser.parse_args(argv)

    src_root = Path(args.source).resolve()
    dst_root = Path(args.target).resolve()
    if not (dst_root / ".git").exists():
        print(f"[FAIL] target is not a git repository: {dst_root}", file=sys.stderr)
        return 2
    if (dst_root / "LICENSE").exists():
        lic_head = (dst_root / "LICENSE").read_text("utf-8", errors="ignore")[:1000].upper()
        if "AGPL" not in lic_head and "GNU AFFERO GENERAL PUBLIC LICENSE" not in lic_head:
            print("[FAIL] target LICENSE does not look like AGPL-3.0-only; aborting for safety", file=sys.stderr)
            return 2

    added, updated, removed, src_files = plan_sync(src_root, dst_root)
    if not added and not updated and not removed:
        print("[FAIL] secret scan blocked sync or invalid arguments" if not src_files else "[OK] jianji-oss already up to date (0 diffs)")
        return 0

    print(f"Sync plan ({src_root} -> {dst_root}):")
    print(f"  source files: {len(src_files)}")
    print(f"  added:        {len(added)}")
    print(f"  updated:      {len(updated)}")
    print(f"  removed:      {len(removed)}")
    for label, lst in (("ADD", added), ("UPD", updated), ("DEL", removed)):
        for item in lst[:30]:
            print(f"    [{label}] {item}")
        if len(lst) > 30:
            print(f"    [{label}] ... +{len(lst) - 30} more")

    if not args.apply:
        print("Dry-run complete. Re-run with --apply to write changes to target.")
        return 0

    apply_sync(dst_root, src_files, added, updated, removed)
    print("[OK] Files synced to target (target LICENSE, licenses/, OSS workflows and .git preserved).")

    if args.commit:
        subprocess.run(["git", "-C", str(dst_root), "add", "-A"], check=True)
        st = subprocess.run(["git", "-C", str(dst_root), "status", "--porcelain"], capture_output=True, text=True, check=True)
        if st.stdout.strip():
            subprocess.run(["git", "-C", str(dst_root), "commit", "-m", args.commit], check=True)
        else:
            print("[OK] Nothing to commit.")
    if args.push:
        subprocess.run(["git", "-C", str(dst_root), "push", "origin", "main"], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
