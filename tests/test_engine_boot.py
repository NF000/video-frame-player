"""VLC 引擎后台引导回归测试。

背景：libvlc_new() 冷启动要加载 plugins/ 下 360 个 DLL，实测隔天首次
启动耗时 78 秒。以前它在 GUI 主线程同步执行，窗口必然「未响应」。
这里验证构造确实发生在后台线程、GUI 主线程不被阻塞、结果通过 Qt
信号回主线程接线，以及失败 / 关窗竞态 / 等待日志等边界。

不依赖真实 VLC，全部在 offscreen Qt 平台下运行。
"""
from __future__ import annotations

import os
import threading
import time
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


def _wait_for(predicate, timeout: float = 5.0, step: float = 0.01) -> bool:
    """轮询等待异步流程完成，期间驱动 Qt 事件循环处理跨线程 queued signal。"""
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        if app is not None:
            app.processEvents()
        time.sleep(step)
    return False


class BootFakeEngine(FakeEngine):
    """记录构造线程、可阻塞 / 可失败的引擎替身。"""

    blocker: threading.Event | None = None
    boom: str | None = None
    last: "BootFakeEngine | None" = None

    def __init__(self, win_id: int) -> None:
        self.win_id = win_id
        self.constructed_in = threading.current_thread().name
        self.released = False
        if BootFakeEngine.boom:
            raise RuntimeError(BootFakeEngine.boom)
        if BootFakeEngine.blocker is not None:
            BootFakeEngine.blocker.wait(5)
        super().__init__(win_id)
        BootFakeEngine.last = self

    def release(self) -> None:
        self.released = True


class EngineBootTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        # 点击轮询探针在 offscreen 下没有真实鼠标，全部短路
        cls._no_button = patch.object(
            VideoWidget, "_left_button_down", return_value=False
        )
        cls._no_button.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._no_button.stop()

    def setUp(self) -> None:
        BootFakeEngine.blocker = None
        BootFakeEngine.boom = None
        BootFakeEngine.last = None
        self.window: MainWindow | None = None
        self._patches = [
            patch("ui.main_window.SessionStore"),
            # 恢复流程会读存档 / 扫目录，与引导测试无关，短路掉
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

    def test_boot_runs_in_worker_thread_and_does_not_block_gui(self) -> None:
        blocker = threading.Event()
        BootFakeEngine.blocker = blocker

        def factory(win_id: int) -> BootFakeEngine:
            return BootFakeEngine(win_id)

        with patch("ui.main_window.VlcEngine", side_effect=factory):
            window = self._make_window()
            started = time.perf_counter()
            window.init_engine()          # 默认 background=True
            elapsed = time.perf_counter() - started

            self.assertLess(elapsed, 0.5, "init_engine 必须立即返回，不能等 libvlc")
            self.assertIsNone(window._engine, "后台构造期间引擎还没接进 UI")
            self.assertTrue(window._engine_boot_started)
            self.assertFalse(window._engine_boot_done)
            self.assertIsNotNone(window._boot_timer, "等待期间应有进度定时器")
            # 主线程此刻仍可正常处理事件（真实场景里就是窗口可拖可点）
            self.app.processEvents()

            blocker.set()
            self.assertTrue(
                _wait_for(lambda: window._engine is not None, timeout=5.0),
                "后台构造完成后应通过信号回主线程接线",
            )
            fake = BootFakeEngine.last
            self.assertIsNotNone(fake)
            self.assertNotEqual(
                fake.constructed_in, threading.current_thread().name,
                "VLC 实例构造不能发生在 GUI 主线程",
            )
            self.assertTrue(window._engine_boot_done)
            self.assertIsNotNone(window._grid)
            self.assertIsNotNone(window._end_bridge)
            self.assertIsNone(window._boot_timer, "就绪后进度定时器应停掉")
            self.assertEqual(fake.win_id, window._video.win_id())

    def test_boot_failure_reports_error_and_keeps_engine_none(self) -> None:
        BootFakeEngine.boom = "libvlc.dll 缺失"
        with patch("ui.main_window.VlcEngine", side_effect=BootFakeEngine), \
                patch("ui.main_window.QMessageBox.critical") as critical:
            window = self._make_window()
            window.init_engine()
            self.assertTrue(
                _wait_for(lambda: window._engine_boot_done, timeout=5.0)
            )
            self.assertIsNone(window._engine)
            self.assertIsNone(window._grid)
            self.assertIsNone(window._boot_timer)
            critical.assert_called_once()
            self.assertIn("libvlc.dll 缺失", str(critical.call_args))

    def test_engine_arriving_after_close_is_released(self) -> None:
        blocker = threading.Event()
        BootFakeEngine.blocker = blocker
        with patch("ui.main_window.VlcEngine", side_effect=BootFakeEngine):
            window = self._make_window()
            window.init_engine()
            window.close()                # 初始化没完成就关窗
            self.assertTrue(window._closing)
            blocker.set()
            self.assertTrue(
                _wait_for(
                    lambda: BootFakeEngine.last is not None
                    and BootFakeEngine.last.released,
                    timeout=5.0,
                ),
                "后到的引擎必须释放，不能接进已关闭的窗口",
            )
            self.assertIsNone(window._engine)

    def test_boot_progress_logs_elapsed_time(self) -> None:
        blocker = threading.Event()
        BootFakeEngine.blocker = blocker
        with patch("ui.main_window.VlcEngine", side_effect=BootFakeEngine):
            window = self._make_window()
            window.init_engine()
            with self.assertLogs("ui.main_window", level="INFO") as captured:
                window._boot_progress()
            self.assertTrue(
                any("VLC 初始化进行中" in line for line in captured.output)
            )
            blocker.set()
            self.assertTrue(_wait_for(lambda: window._engine_boot_done, 5.0))

    def test_synchronous_mode_wires_engine_immediately(self) -> None:
        fake = BootFakeEngine(0)
        with patch("ui.main_window.VlcEngine", return_value=fake):
            window = self._make_window()
            window.init_engine(background=False)
            self.assertIs(window._engine, fake)
            self.assertTrue(window._engine_boot_done)
            self.assertIsNotNone(window._grid)
            self.assertIsNone(window._boot_timer)

    def test_init_engine_is_idempotent(self) -> None:
        fake = BootFakeEngine(0)
        with patch("ui.main_window.VlcEngine", return_value=fake) as ctor:
            window = self._make_window()
            window.init_engine(background=False)
            window.init_engine(background=False)
            ctor.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
