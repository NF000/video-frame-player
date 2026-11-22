"""会话控制器（存档 / 断点恢复）的独立回归测试。

这块逻辑原先只在 MainWindow 集成测试里被间接覆盖，宿主一改就容易连带误伤。
这里用最小宿主替身 + 假存档直接钉住控制器对宿主接口的契约：

* 快照字段来自宿主接口，而不是控制器自己猜；
* 节流 / 恢复未完成时不写盘，避免把上次真实进度覆盖成 0；
* 恢复链路只通过宿主接口做事（load / open_path / notify / apply_preferences）；
* 用户打断（cancel）与引擎失败（abort）后所有排队回调都放弃。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from player.session import SessionState  # noqa: E402
from ui.session_controller import SessionController  # noqa: E402


class FakeEngine:
    def __init__(self, playing: bool = False, busy: bool = False) -> None:
        self.playing = playing
        self.busy = busy
        self.time_ms = 1234
        self.length_ms = 9000

    def is_playing(self) -> bool:
        return self.playing

    def is_busy(self) -> bool:
        return self.busy

    def get_time_ms(self) -> int:
        return self.time_ms

    def get_length_ms(self) -> int:
        return self.length_ms


class FakePlaylist:
    def __init__(self, size: int = 0, index: int = 0) -> None:
        self.size = size
        self.index = index
        self.loaded: tuple | None = None

    def load(self, items, index: int, root=None) -> None:
        self.loaded = (list(items), index, root)
        self.size = len(items)
        self.index = index


class FakeHost:
    """控制器文档里列出的宿主接口，一个不少。"""

    def __init__(self) -> None:
        self.closing = False
        self.engine = FakeEngine()
        self.current_path: Path | None = None
        self.playlist = FakePlaylist()
        self.grid = None
        self.opened: list[tuple[str, bool]] = []
        self.notes: list[tuple[str, int]] = []
        self.applied: list[SessionState] = []
        self.frame_refreshes = 0

    def open_path(self, path: str, reset_rate: bool) -> None:
        self.opened.append((path, reset_rate))

    def notify(self, text: str, ms: int = 0) -> None:
        self.notes.append((text, ms))

    def apply_preferences(self, state: SessionState) -> None:
        self.applied.append(state)

    def rate_value(self) -> float:
        return 2.0

    def volume_value(self) -> int:
        return 55

    def muted_value(self) -> bool:
        return True

    def refresh_frame_info(self) -> None:
        self.frame_refreshes += 1


class FakeStore:
    """只记录调用，不碰磁盘。"""

    def __init__(self, state: SessionState | None = None) -> None:
        self.state = state
        self.saved: list[SessionState] = []
        self.flushed: list[SessionState] = []

    def save(self, state: SessionState) -> None:
        self.saved.append(state)

    def flush(self, state: SessionState) -> None:
        self.flushed.append(state)

    def load(self) -> SessionState | None:
        return self.state


class SessionControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.host = FakeHost()
        self.store = FakeStore()
        self.ctrl = SessionController(self.host, store=self.store)

    def _video(self, tmp: str) -> Path:
        path = Path(tmp) / "a.mp4"
        path.write_bytes(b"fake")
        self.host.current_path = path
        return path

    def test_snapshot_reads_all_host_interfaces(self) -> None:
        path = self._video(tempfile.mkdtemp())
        self.host.engine.playing = True
        self.ctrl.set_folder("D:/v")
        self.ctrl.note_position(45000, 120000)
        state = self.ctrl.snapshot()
        self.assertEqual(state.folder, "D:/v")
        self.assertEqual(state.current_path, str(path))
        self.assertEqual(state.position_ms, 45000)
        self.assertEqual(state.duration_ms, 120000)
        self.assertEqual((state.rate, state.volume, state.muted), (2.0, 55, True))
        self.assertTrue(state.was_playing)

    def test_save_tick_skips_without_path_or_engine(self) -> None:
        self.ctrl.save_tick()
        self.assertEqual(self.store.saved, [])
        self._video(tempfile.mkdtemp())
        self.host.engine = None
        self.ctrl.save_tick()
        self.assertEqual(self.store.saved, [])

    def test_save_tick_skips_while_restore_pending(self) -> None:
        self._video(tempfile.mkdtemp())
        self.ctrl.flow.begin(position_ms=8000, was_playing=True, label="x")
        self.ctrl.save_tick()
        self.assertEqual(self.store.saved, [], "恢复未确认时写盘会覆盖真实进度")

    def test_save_tick_throttles_unchanged_position(self) -> None:
        self._video(tempfile.mkdtemp())
        self.ctrl.note_position(1000, 9000)
        self.ctrl.save_tick()
        self.assertEqual(len(self.store.saved), 1)
        self.ctrl.note_position(1100, 9000)   # 变化 < 1s，且无 dirty
        self.ctrl.save_tick()
        self.assertEqual(len(self.store.saved), 1)
        self.ctrl.mark_dirty()
        self.ctrl.save_tick()
        self.assertEqual(len(self.store.saved), 2)

    def test_save_final_flushes_snapshot(self) -> None:
        self._video(tempfile.mkdtemp())
        self.ctrl.save_final()
        self.assertEqual(len(self.store.flushed), 1)
        self.assertEqual(self.store.flushed[0].position_ms, 1234)

    def test_save_final_skips_without_path(self) -> None:
        self.ctrl.save_final()
        self.assertEqual(self.store.flushed, [])

    def test_restore_single_file_uses_host_interfaces(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video = self._video(tmp)
            self.store.state = SessionState(
                current_path=str(video), position_ms=8000,
                folder="", was_playing=True, rate=2.0, volume=55, muted=True,
            )
            self.ctrl.restore()
            self.assertEqual(len(self.host.applied), 1)
            self.assertEqual(self.host.opened, [(str(video), False)])
            self.assertEqual(self.ctrl.pending_seek_ms, 8000)
            self.assertIn("恢复上次观看", self.host.notes[0][0])

    def test_restore_folder_loads_playlist_and_seeks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            videos = []
            for i in range(2):
                p = folder / f"ep{i}.mp4"
                p.write_bytes(b"fake")
                videos.append(p)
            self.host.current_path = videos[1]
            self.store.state = SessionState(
                folder=str(folder), current_path=str(videos[1]), index=1,
                position_ms=5000, was_playing=False,
            )
            self.ctrl.restore()
            # 目录扫描在后台线程，等扫描结果经 Qt 信号回到主线程
            self.assertTrue(self._wait_for(
                lambda: self.host.playlist.loaded is not None, timeout=5.0
            ))
            items, index, root = self.host.playlist.loaded
            self.assertEqual([p.name for p in items], ["ep0.mp4", "ep1.mp4"])
            self.assertEqual((index, root), (1, str(folder)))
            self.assertEqual(self.ctrl.pending_seek_ms, 5000)

    def test_restore_skips_missing_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.store.state = SessionState(
                current_path=str(Path(tmp) / "gone.mp4"), position_ms=1000,
            )
            self.ctrl.restore()
            self.assertEqual(self.host.opened, [])
            self.assertIn("不存在", self.host.notes[0][0])

    def test_cancel_and_abort_clear_pending_seek(self) -> None:
        self.ctrl.flow.begin(position_ms=8000, was_playing=True, label="x")
        self.assertEqual(self.ctrl.pending_seek_ms, 8000)
        self.ctrl.cancel()
        self.assertIsNone(self.ctrl.pending_seek_ms)
        self.ctrl.flow.begin(position_ms=8000, was_playing=True, label="x")
        self.ctrl.abort()
        self.assertIsNone(self.ctrl.pending_seek_ms)

    @staticmethod
    def _wait_for(predicate, timeout: float) -> bool:
        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            QApplication.processEvents()
            time.sleep(0.02)
        return False


if __name__ == "__main__":
    unittest.main()
