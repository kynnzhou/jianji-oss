"""部署形态判定（deploy_kind.py）测试：纯判断逐种输入过一遍；读真实环境的 current() 用打桩的输入验证。

运行：backend\\.venv\\Scripts\\python -m unittest tests.test_deploy_kind -v
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import deploy_kind


class TestDeployKind(unittest.TestCase):
    def test_declared_wins_over_everything(self):
        # 飞牛应用也跑在容器里：声明优先，才不会被当成「普通 Docker」而给错升级方式
        self.assertEqual(deploy_kind.deploy_kind("linux", "fnos", True), "fnos")
        self.assertEqual(deploy_kind.deploy_kind("linux", "docker", False), "docker")
        # 大小写、首尾空白都认；不认识的声明不生效，照环境走
        self.assertEqual(deploy_kind.deploy_kind("linux", " FnOS ", True), "fnos")
        self.assertEqual(deploy_kind.deploy_kind("linux", "DOCKER", True), "docker")
        self.assertEqual(deploy_kind.deploy_kind("linux", "kubernetes", True), "docker")
        self.assertEqual(deploy_kind.deploy_kind("win32", "kubernetes", False), "windows")

    def test_undeclared_follows_environment(self):
        self.assertEqual(deploy_kind.deploy_kind("linux", None, True), "docker")
        self.assertEqual(deploy_kind.deploy_kind("linux", "", False), "linux")
        self.assertEqual(deploy_kind.deploy_kind("win32", "", False), "windows")
        self.assertEqual(deploy_kind.deploy_kind("darwin", None, False), "linux")

    def test_only_fnos_with_explicit_store_channel_uses_store(self):
        for kind in ("fnos", "docker", "windows", "linux"):
            for declared in (None, "", "manual", "unknown", "store", " Store "):
                with self.subTest(kind=kind, declared=declared):
                    expected = "store" if kind == "fnos" and declared in ("store", " Store ") else None
                    self.assertEqual(deploy_kind.update_channel(kind, declared), expected)

    def test_all_four_kinds_are_reachable(self):
        kinds = {deploy_kind.deploy_kind(p, d, c)
                 for p in ("win32", "linux") for d in (None, "", "fnos", "docker") for c in (True, False)}
        self.assertEqual(kinds, {"windows", "linux", "docker", "fnos"})


class TestCurrent(unittest.TestCase):
    def _current(self, declared, in_container):
        env = dict(os.environ)
        env.pop("JIANJI_DEPLOY", None)
        if declared is not None:
            env["JIANJI_DEPLOY"] = declared
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(deploy_kind.os.path, "exists", return_value=in_container) as exists:
            kind = deploy_kind.current()
        exists.assert_called_once_with(deploy_kind.CONTAINER_MARKER)
        return kind

    def test_reads_declaration_then_container_marker_then_os(self):
        self.assertEqual(self._current("fnos", True), "fnos")
        self.assertEqual(self._current(None, True), "docker")
        # 没声明、不在容器里：按操作系统（测试机可能是 Windows 也可能是 Linux，两种都应如实上报）
        self.assertEqual(self._current(None, False), "windows" if sys.platform.startswith("win") else "linux")


if __name__ == "__main__":
    unittest.main()
