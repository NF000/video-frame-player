"""引擎初始化接线回归测试（同步构造，无后台引导线程）。

v0.5.0 迁移到 libmpv 后实例创建只需几十毫秒，原来的 78 秒 VLC 插件
扫描后台引导线程 + 进度看门狗整块删除。这里验证简化的初始化路径：
构造即接线、失败有提示、重复调用幂等、关窗后引擎被释放。

不依赖真实 mpv，全部在 offscreen Qt 平台下运行。
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.main_window import MainWindow  # noqa: E402
from ui.video_widget import VideoWidget  # noqa: E402

try:
    from tests.test_session import FakeEngine
except ImportError:  # unittest discover -s tests 时的导入路径
    from test_session import FakeEngine


class InitFakeEngine(FakeEngine):
    """可失败的引擎替身，记录构造参数与释放状态。"""

    boom: str | None = None
    last: "InitFakeEngine | None" = None

    def __init__(self, win_id: int) -> None:
        self.win_id = win_id
        self.released = False
        if InitFakeEngine.boom:
            raise RuntimeError(InitFakeEngine.boom)
        super().__init__(win_id)
        InitFakeEngine.last = self

    def release(self) -> None:
        self.released = True


class EngineInitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls._no_button = patch.object(
            VideoWidget, "_left_button_down", return_value=False
        )
        cls._no_button.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._no_button.stop()

    def setUp(self) -> None:
        InitFakeEngine.boom = None
        InitFakeEngine.last = None
        self.window: MainWindow | None = None
        self._patches = [
            patch("ui.session_controller.SessionStore"),
            patch.object(MainWindow, "_restore_session"),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        if self.window is not None:
            self.window.close()
        for item in reversed(self._patches):
            item.stop()

    def _make_window(self) -> MainWindow:
        window = MainWindow()
        self.window = window
        window.show()
        return window

    def test_init_wires_engine_immediately(self) -> None:
        with patch("ui.main_window.VlcEngine", side_effect=InitFakeEngine):
            window = self._make_window()
            window.init_engine()
            self.assertIs(window._engine, InitFakeEngine.last)
            self.assertTrue(window._engine_boot_done)
            self.assertIsNotNone(window._grid)
            self.assertIsNotNone(window._end_bridge)
            self.assertEqual(InitFakeEngine.last.win_id, window._video.win_id())

    def test_init_failure_reports_error_and_keeps_engine_none(self) -> None:
        InitFakeEngine.boom = "libmpv-2.dll 缺失"
        with patch("ui.main_window.VlcEngine", side_effect=InitFakeEngine), \
                patch("ui.main_window.QMessageBox.critical") as critical:
            window = self._make_window()
            window.init_engine()
            self.assertTrue(window._engine_boot_done)
            self.assertIsNone(window._engine)
            self.assertIsNone(window._grid)
            critical.assert_called_once()
            self.assertIn("libmpv-2.dll 缺失", str(critical.call_args))

    def test_close_releases_engine(self) -> None:
        with patch("ui.main_window.VlcEngine", side_effect=InitFakeEngine):
            window = self._make_window()
            window.init_engine()
            engine = InitFakeEngine.last
            window.close()
            self.assertTrue(engine.released)
            self.window = None   # tearDown 不再重复 close

    def test_init_engine_is_idempotent(self) -> None:
        with patch("ui.main_window.VlcEngine", side_effect=InitFakeEngine) as ctor:
            window = self._make_window()
            window.init_engine()
            window.init_engine()
            ctor.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
