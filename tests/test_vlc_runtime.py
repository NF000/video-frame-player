"""VLC 运行时定位与加载：查找优先级、插件目录、DLL 路径约定的测试。

用临时目录 + mock ctypes，不依赖本机真实 VLC，也不 import python-vlc。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from player import vlc_runtime


class CandidateRootsTests(unittest.TestCase):
    def test_env_dir_has_top_priority(self) -> None:
        with patch.dict(os.environ, {"VLC_LIB_DIR": "D:/custom/vlc"}):
            roots = vlc_runtime._candidate_roots()
        self.assertEqual(roots[0], Path("D:/custom/vlc"))

    def test_system_vlc_paths_are_considered(self) -> None:
        roots = [str(p) for p in vlc_runtime._candidate_roots()]
        self.assertTrue(any("VideoLAN" in p for p in roots))

    def test_roots_are_deduplicated_case_insensitively(self) -> None:
        roots = vlc_runtime._candidate_roots()
        keys = [str(p).lower() for p in roots]
        self.assertEqual(len(keys), len(set(keys)))


class LocateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.good = self.root / "good"
        self.bad = self.root / "bad"
        self.good.mkdir()
        self.bad.mkdir()
        for name in vlc_runtime.REQUIRED_FILES:
            (self.good / name).write_bytes(b"")
        (self.good / "plugins").mkdir()
        (self.bad / "libvlc.dll").write_bytes(b"")  # 少一个 DLL

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_skips_incomplete_dir(self) -> None:
        with patch.object(
            vlc_runtime, "_candidate_roots", return_value=[self.bad, self.good],
        ):
            self.assertEqual(vlc_runtime.locate(), self.good)

    def test_raises_when_nothing_found(self) -> None:
        with patch.object(vlc_runtime, "_candidate_roots", return_value=[]):
            with self.assertRaises(vlc_runtime.VLCRuntimeNotFound) as ctx:
                vlc_runtime.locate()
        self.assertIn("找不到 VLC 运行时", str(ctx.exception))

    def test_requires_plugins_dir(self) -> None:
        (self.good / "plugins").rmdir()
        with patch.object(vlc_runtime, "_candidate_roots", return_value=[self.good]), \
                patch.dict(os.environ, {}, clear=True), \
                patch("ctypes.CDLL", return_value=object()), \
                patch("os.add_dll_directory", create=True, return_value=object()):
            with self.assertRaises(vlc_runtime.VLCRuntimeNotFound) as ctx:
                vlc_runtime.prepare()
        self.assertIn("插件目录", str(ctx.exception))

    def test_prepare_returns_lib_and_plugin_dirs(self) -> None:
        with patch.object(vlc_runtime, "_candidate_roots", return_value=[self.good]), \
                patch.dict(os.environ, {}, clear=True), \
                patch("ctypes.CDLL", return_value=object()), \
                patch("os.add_dll_directory", create=True, return_value=object()):
            lib_dir, plugins_dir = vlc_runtime.prepare()
        self.assertEqual(lib_dir, self.good)
        self.assertEqual(plugins_dir, self.good / "plugins")

    def test_dll_load_failure_has_readable_message(self) -> None:
        with patch.object(vlc_runtime, "_candidate_roots", return_value=[self.good]), \
                patch.dict(os.environ, {}, clear=True), \
                patch("ctypes.CDLL", side_effect=OSError("bad image")), \
                patch("os.add_dll_directory", create=True, return_value=object()):
            with self.assertRaises(vlc_runtime.VLCRuntimeNotFound) as ctx:
                vlc_runtime.prepare()
        self.assertIn("同为 64 位", str(ctx.exception))


class PrepareEnvTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.lib = self.root / "vlc"
        self.lib.mkdir()
        for name in vlc_runtime.REQUIRED_FILES:
            (self.lib / name).write_bytes(b"")
        (self.lib / "plugins").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_env_variables_inside_patch_are_correct(self) -> None:
        env = os.environ.copy()
        with patch.object(vlc_runtime, "_candidate_roots", return_value=[self.lib]), \
                patch.dict(os.environ, env, clear=True), \
                patch("ctypes.CDLL", return_value=object()), \
                patch("os.add_dll_directory", create=True, return_value=object()):
            vlc_runtime.prepare()
            self.assertEqual(
                os.environ["PYTHON_VLC_LIB_PATH"],
                str(self.lib / "libvlc.dll"),
            )
            self.assertEqual(
                os.environ["PYTHON_VLC_MODULE_PATH"],
                str(self.lib / "plugins"),
            )
            self.assertEqual(
                os.environ["VLC_PLUGIN_PATH"], str(self.lib / "plugins"),
            )
            self.assertTrue(os.environ["PATH"].startswith(str(self.lib)))


if __name__ == "__main__":
    unittest.main()
