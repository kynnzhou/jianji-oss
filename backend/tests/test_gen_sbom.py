"""Unit tests for tools/gen-sbom.py (deterministic CycloneDX 1.5 SBOM & SHA256SUMS)."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import importlib.util

_SPEC = importlib.util.spec_from_file_location("gen_sbom", ROOT / "tools" / "gen-sbom.py")
gen_sbom = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gen_sbom)


class TestGenSbom(unittest.TestCase):
    def test_deterministic_sbom_and_verify(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            req = td_path / "requirements.txt"
            req.write_text("# comment\nfastapi==0.115.0\nuvicorn[standard]==0.32.1\n", encoding="utf-8")

            doc1 = gen_sbom.build_sbom(
                app_version="1.0.44",
                requirements_path=req,
                source_timestamp="2026-12-18T00:00:00Z",
            )
            doc2 = gen_sbom.build_sbom(
                app_version="1.0.44",
                requirements_path=req,
                source_timestamp="2026-12-18T00:00:00Z",
            )
            self.assertEqual(doc1, doc2, "same pins & timestamp must produce identical SBOM")
            self.assertEqual(doc1["bomFormat"], "CycloneDX")
            self.assertEqual(doc1["specVersion"], "1.5")
            names = [c["name"] for c in doc1["components"]]
            self.assertEqual(names, ["fastapi", "uvicorn"])

            sbom_file = td_path / "sbom.cdx.json"
            sbom_file.write_text(json.dumps(doc1, indent=2), encoding="utf-8")
            self.assertEqual(gen_sbom.verify_sbom(sbom_file, req), [])

            # Pin drift must be detected
            req.write_text("fastapi==0.115.1\nuvicorn==0.32.1\nhttpx==0.27.2\n", encoding="utf-8")
            errs = gen_sbom.verify_sbom(sbom_file, req)
            self.assertTrue(any("fastapi" in e for e in errs))
            self.assertTrue(any("httpx" in e for e in errs))

    def test_sha256sums_order_and_format(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            f_b = td_path / "b.txt"
            f_a = td_path / "a.txt"
            f_b.write_text("hello\n", encoding="utf-8")
            f_a.write_text("world\n", encoding="utf-8")
            out = gen_sbom.generate_sha256sums([f_b, f_a], base_dir=td_path)
            lines = out.strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertTrue(lines[0].endswith("  a.txt"))
            self.assertTrue(lines[1].endswith("  b.txt"))
            self.assertEqual(len(lines[0].split()[0]), 64)

    def test_repo_requirements_sbom_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            sbom_file = Path(td) / "jianji-sbom.cdx.json"
            rc = gen_sbom.main(["--requirements", str(ROOT / "backend" / "requirements.txt"),
                                "--output", str(sbom_file)])
            self.assertEqual(rc, 0)
            errs = gen_sbom.verify_sbom(sbom_file, ROOT / "backend" / "requirements.txt")
            self.assertEqual(errs, [])


class TestShippedPins(unittest.TestCase):
    """实际打进产物里的版本 = 依赖锁里的版本。"""

    def test_ci_build_step_pins_pynacl_at_the_locked_version(self):
        """release.yml 装完依赖锁之后还会显式再装一次 pynacl（与 PyInstaller 同一步）：它钉的版本必须与
        backend/requirements-service.txt 一致——钉旧了，进安装包的就是这一行盖回去的旧版。
        2026-12-24 把锁升到 1.6.2（CVE-2025-69277）时这一行还留着 1.5.0。"""
        locked = re.search(r"^pynacl==(\S+)",
                           (ROOT / "backend" / "requirements-service.txt").read_text(encoding="utf-8"), re.M)
        pinned = re.search(r"pip install [^\n]*\bpynacl==(\S+)",
                           (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
        self.assertIsNotNone(locked, "依赖锁里应有 pynacl")
        self.assertIsNotNone(pinned, "release.yml 构建步骤应显式安装 pynacl；不再显式安装时请连同本用例一起删")
        self.assertEqual(pinned.group(1), locked.group(1), "流水线钉的 pynacl 与依赖锁不一致，安装包里装的不是锁里的版本")


if __name__ == "__main__":
    unittest.main()
