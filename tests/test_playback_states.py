"""主窗口层新增行为：Error 提示、播完重播、毫秒刻度进度条、时间码跳转。

这些用例都跑 offscreen Qt + 假引擎，不碰真实 VLC 与真实存档。
"""
from __future__ import annotations

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.main_window import MainWindow, PROGRESS_MAX  # noqa: E402

try:
    from tests.test_session import FakeEngine
except ImportError:  # unittest discover -s tests 时的导入路径
    from test_session import FakeEngine


@contextmanager
def _window_with(fake):
    with patch("ui.main_window.VlcEngine", return_value=fake), \
            patch("ui.session_controller.SessionStore"):
        window = MainWindow()
        window.show()
        window.init_engine(background=False)
        window._video._poll_timer.stop()
        try:
            yield window
        finally:
            window.close()
            # 排空还在队列里的单次回调（假引擎的 open 是异步的）：
            # 让它们在窗口还活着时跑完，否则留给下一个用例去踩已销毁的对象
            QTest.qWait(60)


class PlaybackStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_ended_video_replays_from_start(self) -> None:
        fake = FakeEngine(0)
        fake._ended = True
        with _window_with(fake) as window:
            window._on_toggle_play()
            self.assertEqual(fake.replay_calls, 1, "播完后按空格应从头重播")
            self.assertFalse(fake._ended)
            self.assertTrue(fake.playing)
            self.assertIn("重播", window.statusBar().currentMessage())

    def test_error_state_is_reported_once_per_file(self) -> None:
        fake = FakeEngine(0)
        fake._error = True
        with _window_with(fake) as window:
            window.current_path = Path("D:/videos/broken.mp4")
            with self.assertLogs("ui.main_window", level="ERROR") as captured:
                window._tick()
                window._tick()
                window._tick()
            messages = [line for line in captured.output if "Error 状态" in line]
            self.assertEqual(len(messages), 1, "同一个文件只应报一次")
            self.assertIn("无法播放", window.statusBar().currentMessage())

    def test_error_report_resets_on_new_file(self) -> None:
        fake = FakeEngine(0)
        fake._error = True
        with _window_with(fake) as window:
            window.current_path = Path("D:/videos/a.mp4")
            window._tick()
            window.open_file("D:/videos/b.mp4")
            fake._error = True
            window.current_path = Path("D:/videos/b.mp4")
            with self.assertLogs("ui.main_window", level="ERROR") as captured:
                window._tick()
            self.assertEqual(
                len([line for line in captured.output if "Error 状态" in line]), 1
            )


class ProgressPrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_progress_bar_uses_millisecond_range(self) -> None:
        fake = FakeEngine(0)   # get_length_ms() == 120000
        with _window_with(fake) as window:
            window._update_progress(45000, fake.get_length_ms())
            self.assertEqual(window._progress.maximum(), 120000,
                             "进度条应按毫秒刻度，而不是千分比")
            self.assertEqual(window._progress.value(), 45000)
            self.assertEqual(window._seek_target_ms(), 45000)

    def test_slider_release_seeks_exact_millisecond(self) -> None:
        fake = FakeEngine(0)
        with _window_with(fake) as window:
            window._update_progress(0, fake.get_length_ms())
            window._on_slider_pressed()
            window._progress.setValue(61234)   # 千分比刻度下这里会偏几十毫秒
            window._on_slider_released()
            self.assertEqual(fake.seek_calls[-1], 61234)

    def test_unknown_length_falls_back_to_default_range(self) -> None:
        fake = FakeEngine(0)
        with _window_with(fake) as window:
            window._update_progress(0, 0)
            self.assertEqual(window._progress.maximum(), PROGRESS_MAX)


class TimecodeEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_timecode_seeks_exact_position(self) -> None:
        fake = FakeEngine(0)   # 长度 120000ms
        with _window_with(fake) as window:
            window._time_edit.setText("00:01:05.250")
            window._on_timecode_committed()
            self.assertEqual(fake.seek_calls[-1], 65250)
            self.assertEqual(window._time_edit.text(), "", "跳转后应清空输入框")
            self.assertIn("00:01:05.250", window.statusBar().currentMessage())

    def test_timecode_is_clamped_to_length(self) -> None:
        fake = FakeEngine(0)
        with _window_with(fake) as window:
            window._time_edit.setText("00:09:00.000")   # 540s > 120s
            window._on_timecode_committed()
            self.assertEqual(fake.seek_calls[-1], 119999)

    def test_invalid_timecode_shows_format_hint_and_does_not_seek(self) -> None:
        fake = FakeEngine(0)
        with _window_with(fake) as window:
            window._time_edit.setText("abc")
            window._on_timecode_committed()
            self.assertEqual(fake.seek_calls, [])
            self.assertIn("时间码格式", window.statusBar().currentMessage())

    def test_space_does_not_toggle_while_typing_timecode(self) -> None:
        fake = FakeEngine(0)
        with _window_with(fake) as window:
            # offscreen 下窗口不一定是活动窗口，直接让 focusWidget() 指向输入框，
            # 验证的是「快捷键让路」这条逻辑本身，而不是 Qt 的焦点策略
            with patch("ui.main_window.QApplication.focusWidget",
                       return_value=window._time_edit):
                window._on_toggle_play()
            self.assertTrue(fake.playing, "输入时间码时空格不应切换播放")


if __name__ == "__main__":
    unittest.main()
