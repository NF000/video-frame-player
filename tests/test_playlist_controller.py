"""播放列表控制器（切集 / 播完自动续播）的回归测试。

抽出来之前，这块状态机（``expect_end`` / ``advancing``）只被「主窗口 + 假
引擎 + 假存档」的集成测试间接覆盖，而且自动续播本身一条用例都没有。这里
用最小宿主替身直接钉住它的时序：

* Ended 只消费一次（不能一拍连跳两集）；
* 手动停止后不自动续播；
* 从头重播后要先离开 Ended 才能再次自动切集。
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QListWidget  # noqa: E402

from ui.playlist_controller import PlaylistController, common_root  # noqa: E402


class FakeEngine:
    """只提供控制器用到的两个查询。"""

    def __init__(self, ended: bool = False, busy: bool = False) -> None:
        self.ended = ended
        self.busy = busy

    def is_busy(self) -> bool:
        return self.busy

    def is_end_reached(self) -> bool:
        return self.ended


class FakeHost:
    """最小宿主：记录控制器要求它做的事。"""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.notes: list[str] = []
        self.titles: list[str] = []

    def open_path(self, path: str, reset_rate: bool = True) -> None:
        self.opened.append(str(path))

    def notify(self, text: str, ms: int = 0) -> None:
        self.notes.append(text)

    def set_window_title(self, media: str = "") -> None:
        self.titles.append(media)


class PlaylistControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.host = FakeHost()
        self.list = QListWidget()
        self.ctrl = PlaylistController(self.list, self.host)
        self.items = [Path(f"D:/v/ep{i}.mp4") for i in range(1, 4)]

    def test_load_plays_first_and_highlights(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        self.assertEqual(self.host.opened, [str(self.items[0])])
        self.assertEqual(self.ctrl.index, 0)
        self.assertEqual(self.list.count(), 3)
        self.assertIn("[1/3]", self.host.titles[-1])
        self.assertTrue(self.list.item(0).font().bold(), "当前项应加粗高亮")

    def test_auto_advance_consumes_end_once(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        engine = FakeEngine(ended=False)
        self.ctrl.try_auto_advance(engine)   # 正常播放中：解锁
        engine.ended = True
        self.ctrl.try_auto_advance(engine)
        self.assertEqual(self.ctrl.index, 1, "播完应切到下一集")
        # 新一集还没离开 Ended 状态：再来几拍不能继续跳
        self.ctrl.try_auto_advance(engine)
        self.ctrl.try_auto_advance(engine)
        self.assertEqual(self.ctrl.index, 1)
        # 新视频真正开始播了，解锁下一轮
        engine.ended = False
        self.ctrl.try_auto_advance(engine)
        engine.ended = True
        self.ctrl.try_auto_advance(engine)
        self.assertEqual(self.ctrl.index, 2)

    def test_manual_stop_never_advances(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        self.ctrl.mark_stopped()
        self.ctrl.try_auto_advance(FakeEngine(ended=True))
        self.assertEqual(self.ctrl.index, 0)

    def test_replay_waits_until_state_leaves_ended(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        self.ctrl.mark_replay()
        self.ctrl.try_auto_advance(FakeEngine(ended=True))
        self.assertEqual(self.ctrl.index, 0, "重播途中不能被判成播完")
        engine = FakeEngine(ended=False)
        self.ctrl.try_auto_advance(engine)
        engine.ended = True
        self.ctrl.try_auto_advance(engine)
        self.assertEqual(self.ctrl.index, 1)

    def test_busy_engine_is_skipped(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        self.ctrl.try_auto_advance(FakeEngine(ended=True, busy=True))
        self.assertEqual(self.ctrl.index, 0)

    def test_end_of_playlist_reports_and_stops(self) -> None:
        self.ctrl.load(self.items, 2, root="D:/v")
        engine = FakeEngine(ended=False)
        self.ctrl.try_auto_advance(engine)   # 解锁
        engine.ended = True
        self.ctrl.try_auto_advance(engine)
        self.assertEqual(self.ctrl.index, 2)
        self.assertTrue(any("播放列表已播完" in note for note in self.host.notes))

    def test_next_and_previous(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        self.ctrl.play_next()
        self.assertEqual(self.ctrl.index, 1)
        self.assertIn("下一个视频", self.host.notes)
        self.ctrl.play_previous()
        self.assertEqual(self.ctrl.index, 0)
        self.ctrl.play_previous()
        self.assertEqual(self.ctrl.index, 0)
        self.assertIn("已经是第一个", self.host.notes)

    def test_clear_resets_list(self) -> None:
        self.ctrl.load(self.items, 0, root="D:/v")
        self.ctrl.clear()
        self.assertEqual(self.ctrl.size, 0)
        self.assertEqual(self.list.count(), 0)

    def test_common_root_of_same_dir_files(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            files = []
            for name in ("ep1.mp4", "ep2.mp4"):
                path = base / name
                path.write_bytes(b"fake")
                files.append(path)
            self.assertEqual(common_root(files), base)

    def test_common_root_of_different_drives_is_none(self) -> None:
        self.assertIsNone(common_root([Path("D:/a.mp4"), Path("E:/b.mp4")]))


if __name__ == "__main__":
    unittest.main()
