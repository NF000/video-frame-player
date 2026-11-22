"""应用支撑模块：版本号标题、文件日志初始化与启动现场的回归测试。"""
from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from player import app_meta, log_setup


class AppMetaTests(unittest.TestCase):
    def test_window_title_contains_version(self) -> None:
        title = app_meta.window_title()
        self.assertIn(app_meta.APP_NAME, title)
        self.assertIn(app_meta.__version__, title)

    def test_window_title_with_media(self) -> None:
        title = app_meta.window_title(media="ep2.mp4")
        self.assertTrue(title.startswith("ep2.mp4 - "))
        self.assertIn(app_meta.__version__, title)

    def test_version_is_semver_like(self) -> None:
        parts = app_meta.__version__.split(".")
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(p.isdigit() for p in parts))


class LogSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # data_root() 内部 resolve()，CI runner 上 tempfile 给的是 8.3 短名
        # (RUNNER~1)，不 resolve 会和展开后的长路径比较失败。
        self.root = Path(self._tmp.name).resolve()
        self._logger = logging.getLogger()
        self._original_handlers = list(self._logger.handlers)
        self._original_level = self._logger.level

    def tearDown(self) -> None:
        # Windows 上 RotatingFileHandler 不 close() 就删临时目录会 WinError 32
        for handler in list(self._logger.handlers):
            self._logger.removeHandler(handler)
            if getattr(handler, "_vfp_handler", False):
                handler.close()
        for handler in self._original_handlers:
            self._logger.addHandler(handler)
        self._logger.setLevel(self._original_level)
        self._tmp.cleanup()

    def test_setup_creates_log_directory_and_file(self) -> None:
        path = self.root / "logs" / "app.log"
        self.assertEqual(log_setup.setup_logging(path), path)
        self.assertTrue(path.parent.is_dir())

    def test_file_handler_receives_records(self) -> None:
        path = self.root / "logs" / "app.log"
        log_setup.setup_logging(path)
        logging.getLogger("vfp.test").info("hello-from-test")
        for handler in self._logger.handlers:
            handler.flush()
        self.assertIn("hello-from-test", path.read_text(encoding="utf-8"))

    def test_debug_goes_to_file_not_console(self) -> None:
        path = self.root / "logs" / "app.log"
        log_setup.setup_logging(path)
        logging.getLogger("vfp.test").debug("debug-marker")
        for handler in self._logger.handlers:
            handler.flush()
        self.assertIn("debug-marker", path.read_text(encoding="utf-8"))
        tagged = [
            h for h in self._logger.handlers
            if getattr(h, "_vfp_handler", False)
        ]
        self.assertEqual(len(tagged), 2)
        self.assertEqual(
            sorted(h.level for h in tagged),
            sorted([logging.DEBUG, logging.INFO]),
        )

    def test_setup_is_idempotent(self) -> None:
        path = self.root / "logs" / "app.log"
        log_setup.setup_logging(path)
        log_setup.setup_logging(path)
        tagged = [
            h for h in self._logger.handlers
            if getattr(h, "_vfp_handler", False)
        ]
        self.assertEqual(len(tagged), 2)

    def test_unwritable_path_returns_none_without_raising(self) -> None:
        blocker = self.root / "not-a-dir"
        blocker.write_text("blocked", encoding="utf-8")
        self.assertIsNone(log_setup.setup_logging(blocker / "logs" / "app.log"))

    def test_default_log_path_uses_data_root(self) -> None:
        with patch.dict(os.environ, {"VFP_DATA_DIR": str(self.root)}):
            self.assertEqual(
                log_setup.default_log_path(),
                self.root / "logs" / "app.log",
            )

    def test_startup_banner_writes_version_and_data_root(self) -> None:
        path = self.root / "logs" / "app.log"
        log_setup.setup_logging(path)
        with patch("player.log_setup.data_root", return_value=self.root), \
                patch("player.log_setup.default_log_path", return_value=path):
            log_setup.log_startup_banner()
        for handler in self._logger.handlers:
            handler.flush()
        content = path.read_text(encoding="utf-8")
        self.assertIn(app_meta.__version__, content)
        self.assertIn(str(self.root), content)


if __name__ == "__main__":
    unittest.main()
