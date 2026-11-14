"""打包后 VLC 插件缓存修复的回归测试。

用临时目录模拟「PyInstaller 改掉 DLL mtime、缓存文件失配」这一幕，
验证 sync_plugin_cache.py 能把官方缓存重新变有效，且不碰 DLL 内容。
纯文件系统测试，不需要真实 VLC、Qt 或视频文件。
"""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from build import sync_plugin_cache as spc

DLL_NAMES = (
    "codec/liba_plugin.dll",
    "codec/libb_plugin.dll",
    "access/libfilesystem_plugin.dll",
)
OFFICIAL_MTIME_NS = 1_700_000_000_000_000_000
PACKED_MTIME_NS = 1_730_000_000_000_000_000


class SyncPluginCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "vendor" / "plugins"
        self.dst = self.root / "dist" / "_internal" / "plugins"
        for name in DLL_NAMES:
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.dst / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_bytes(name.encode("utf-8"))
            os.utime(self.src / name,
                     ns=(OFFICIAL_MTIME_NS, OFFICIAL_MTIME_NS))
        self.cache = b"cache vlc 3.0.24\n" + b"\n".join(
            n.encode("utf-8") for n in DLL_NAMES
        )
        (self.src / spc.CACHE_NAME).write_bytes(self.cache)
        self._simulate_pyinstaller()

    def _simulate_pyinstaller(self) -> None:
        """内容照抄、mtime 改成打包时刻、缓存换成失配/损坏的版本。"""
        for name in DLL_NAMES:
            dst = self.dst / name
            dst.write_bytes((self.src / name).read_bytes())
            os.utime(dst, ns=(PACKED_MTIME_NS, PACKED_MTIME_NS))
        (self.dst / spc.CACHE_NAME).write_bytes(b"cache vlc 3.0.24\n")

    def _mtime(self, path: Path) -> int:
        return path.stat().st_mtime_ns

    def test_sync_restores_mtimes_and_official_cache(self) -> None:
        result = spc.sync(self.src, self.dst)
        self.assertEqual(result["dlls"], len(DLL_NAMES))
        self.assertEqual(result["cache"], "copied")
        self.assertEqual(result["missing"], [])
        self.assertEqual((self.dst / spc.CACHE_NAME).read_bytes(), self.cache)
        for name in DLL_NAMES:
            self.assertEqual(self._mtime(self.dst / name), OFFICIAL_MTIME_NS)
            self.assertEqual((self.dst / name).read_bytes(),
                             (self.src / name).read_bytes())

    def test_sync_is_idempotent(self) -> None:
        self.assertEqual(spc.sync(self.src, self.dst)["cache"], "copied")
        again = spc.sync(self.src, self.dst)
        self.assertEqual(again["cache"], "unchanged")
        self.assertEqual(again["dlls"], len(DLL_NAMES))
        for name in DLL_NAMES:
            self.assertEqual(self._mtime(self.dst / name), OFFICIAL_MTIME_NS)

    def test_sync_does_not_touch_unrelated_target_dll(self) -> None:
        extra = self.dst / "gui" / "libqt_plugin.dll"
        extra.parent.mkdir(exist_ok=True)
        extra.write_bytes(b"extra")
        os.utime(extra, ns=(PACKED_MTIME_NS, PACKED_MTIME_NS))
        spc.sync(self.src, self.dst)
        self.assertEqual(self._mtime(extra), PACKED_MTIME_NS)
        self.assertEqual(extra.read_bytes(), b"extra")

    def test_sync_reports_dll_missing_in_target(self) -> None:
        (self.dst / DLL_NAMES[0]).unlink()
        result = spc.sync(self.src, self.dst)
        self.assertEqual(result["dlls"], len(DLL_NAMES) - 1)
        self.assertEqual(result["missing"], [DLL_NAMES[0]])

    def test_missing_source_cache_still_syncs_mtimes(self) -> None:
        (self.src / spc.CACHE_NAME).unlink()
        result = spc.sync(self.src, self.dst)
        self.assertEqual(result["cache"], "missing-source-cache")
        self.assertEqual(result["dlls"], len(DLL_NAMES))
        self.assertEqual(self._mtime(self.dst / DLL_NAMES[0]),
                         OFFICIAL_MTIME_NS)

    def test_main_cli_success_and_usage_error(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(spc.main([str(self.dst), str(self.src)]), 0)
            self.assertEqual(spc.main(["a", "b", "c"]), 2)
        self.assertIn("restored mtime for 3 DLL", out.getvalue())
        self.assertEqual(self._mtime(self.dst / DLL_NAMES[0]),
                         OFFICIAL_MTIME_NS)

    def test_main_missing_target_returns_error(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(spc.main([str(self.root / "nope"), str(self.src)]), 1)
        self.assertIn("[ERROR]", err.getvalue())

    def test_main_warns_when_source_cache_missing(self) -> None:
        (self.src / spc.CACHE_NAME).unlink()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(spc.main([str(self.dst), str(self.src)]), 0)
        self.assertIn("[WARN]", err.getvalue())


if __name__ == "__main__":
    unittest.main()
