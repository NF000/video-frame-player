"""打包产物目录解析的回归测试（P0 事故的守门人）。

事故原貌：产物被改名成 ``dist/VideoFramePlayer-v0.3.1``，而 backup_runtime.py
仍写死 ``dist/VideoFramePlayer``，于是「重打包不丢观看记录」静默失效，
构建输出还一切正常。v0.5.0 迁移后 sync_plugin_cache.py 随 VLC 一起删除。

这里钉住三件事：
  1. 目录名只有 build/build_const.py 一处定义；
  2. 解析支持版本化命名（取最新）与手工改名（VFP_DIST_DIR）；
  3. 「dist 根还没有」和「dist 根有但对不上号」必须区分开 —— 前者安静跳过，
     后者必须抛错，不能返回 0 装没事。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build import build_const


def _touch_dir(path: Path, mtime: float) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.utime(path, (mtime, mtime))
    return path


class ResolveDistDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dist = Path(self._tmp.name) / "dist"
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop(build_const.DIST_ENV, None)

    def test_no_script_hardcodes_the_output_name(self) -> None:
        """spec / bat / backup 都必须从 build_const 取名字，不能再硬编码。"""
        root = build_const.PROJECT_ROOT
        for rel in ("build/backup_runtime.py", "build/build_exe.spec",
                    "build/build_exe.bat"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("build_const", text, f"{rel} 应从 build_const 取产物目录名")

    def test_prefers_default_name(self) -> None:
        preferred = _touch_dir(self.dist / build_const.OUTPUT_NAME, 1000)
        _touch_dir(self.dist / "VideoFramePlayer-v9.9.9", 5000)
        self.assertEqual(build_const.resolve_dist_dir(root=self.dist), preferred)

    def test_falls_back_to_newest_versioned_dir(self) -> None:
        old = _touch_dir(self.dist / "VideoFramePlayer-v0.3.0", 1000)
        new = _touch_dir(self.dist / "VideoFramePlayer-v0.3.1", 5000)
        self.assertNotEqual(old, new)
        self.assertEqual(build_const.resolve_dist_dir(root=self.dist), new)

    def test_env_override_wins(self) -> None:
        _touch_dir(self.dist / build_const.OUTPUT_NAME, 1000)
        custom = _touch_dir(Path(self._tmp.name) / "custom-out", 2000)
        with patch.dict(os.environ, {build_const.DIST_ENV: str(custom)}):
            self.assertEqual(build_const.resolve_dist_dir(root=self.dist), custom)

    def test_explicit_name(self) -> None:
        named = _touch_dir(self.dist / "whatever", 1000)
        self.assertEqual(
            build_const.resolve_dist_dir(name="whatever", root=self.dist), named
        )

    def test_dist_root_without_candidates_raises(self) -> None:
        self.dist.mkdir(parents=True, exist_ok=True)
        _touch_dir(self.dist / "unrelated", 1000)
        with self.assertRaises(build_const.DistNotFound) as ctx:
            build_const.resolve_dist_dir(root=self.dist)
        self.assertIn("找不到", str(ctx.exception))

    def test_missing_dist_root_is_silent(self) -> None:
        # 首次打包：dist 还不存在，属于正常情况，调用方应安静跳过
        self.assertIsNone(build_const.try_resolve_dist_dir(root=self.dist))
        with self.assertRaises(build_const.DistNotFound):
            build_const.resolve_dist_dir(root=self.dist)

    def test_bad_env_override_raises(self) -> None:
        self.dist.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, {build_const.DIST_ENV: str(self.dist / "nope")}):
            with self.assertRaises(build_const.DistNotFound):
                build_const.resolve_dist_dir(root=self.dist)

    def test_cli_prints_path_or_fails(self) -> None:
        import contextlib
        import io

        out = _touch_dir(self.dist / build_const.OUTPUT_NAME, 1000)
        buf = io.StringIO()
        with patch.object(build_const, "DEFAULT_DIST_ROOT", self.dist), \
                contextlib.redirect_stdout(buf):
            self.assertEqual(build_const.main([]), 0)
        self.assertEqual(buf.getvalue().strip(), str(out))

        empty = Path(self._tmp.name) / "empty-dist"
        empty.mkdir()
        err = io.StringIO()
        with patch.object(build_const, "DEFAULT_DIST_ROOT", empty), \
                contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build_const.main([]), 1)
        self.assertIn("[ERROR]", err.getvalue())


if __name__ == "__main__":
    unittest.main()
