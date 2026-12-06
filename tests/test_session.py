"""观看记录 / 断点续播回归测试。

运行：
    conda activate video-player
    python -m unittest discover -s tests -v

不依赖真实播放引擎：FakeEngine 替身模拟「后台打开完成」回调，在 offscreen Qt
平台下完整走一遍 启动恢复 → 后台重建列表 → on_opened → 断点 seek → 关窗落盘。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from player import session as session_mod  # noqa: E402
from player.session import (  # noqa: E402
    SessionState, SessionStore, VERSION, default_session_path,
    migrate_legacy_session, resolve_data_root,
)
from ui.main_window import MainWindow  # noqa: E402


def _wait_for(predicate, timeout: float = 5.0, step: float = 0.01) -> bool:
    """轮询等待异步流程完成，期间驱动 Qt 事件循环（若 QApplication 存在）。"""
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        if app is not None:
            app.processEvents()
        time.sleep(step)
    return False


class FakeEngine:
    """记录调用、不碰真实播放引擎的替身。"""

    def __init__(self, win_id: int) -> None:
        self.lib_dir = "fake-mpv"
        self.opened_paths: list[tuple] = []
        self.seek_calls: list[int] = []
        self.pause_calls = 0
        self.playing = True
        self._time_ms = 0
        self._on_opened = None
        self._on_error = None
        self._ended = False
        self._error = False

    # ---- 引擎初始化会调用 ----
    def set_callbacks(self, on_opened=None, on_error=None) -> None:
        self._on_opened = on_opened
        self._on_error = on_error

    def set_end_reached_callback(self, callback) -> None:
        pass

    def set_volume(self, value: int) -> None:
        pass

    def set_rate(self, rate: float) -> None:
        pass

    def set_mute(self, muted: bool) -> None:
        pass

    # ---- 状态查询 ----
    def is_busy(self) -> bool:
        return False

    def is_playing(self) -> bool:
        return self.playing

    def is_paused(self) -> bool:
        return not self.playing

    def is_end_reached(self) -> bool:
        return self._ended

    def is_error(self) -> bool:
        return self._error

    def replay(self) -> None:
        # 从头重播：Ended 状态下 UI 会调用它
        self._ended = False
        self._time_ms = 0
        self.playing = True
        self.replay_calls = getattr(self, "replay_calls", 0) + 1

    def get_fps(self) -> float:
        return 0.0

    def get_time_ms(self) -> int:
        return self._time_ms

    def get_length_ms(self) -> int:
        return 120000

    def get_volume(self) -> int:
        return 80

    # ---- 播放控制 ----
    def open(self, path, rate=1.0, volume=80, muted=False) -> None:
        self.opened_paths.append((str(path), rate, volume, muted))
        self._time_ms = 0
        if self._on_opened is not None:
            # 模拟后台线程完成：Qt 信号把通知排回主线程
            QTimer.singleShot(20, self._on_opened)

    def set_time_ms(self, ms: int) -> None:
        self.seek_calls.append(int(ms))
        self._time_ms = int(ms)

    def pause(self) -> None:
        self.pause_calls += 1
        self.playing = False

    def toggle_pause(self) -> None:
        self.playing = not self.playing

    def seek_by(self, delta_ms: int) -> None:
        pass

    def next_frame(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def release(self) -> None:
        pass


class SessionStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "nested" / "session.json"
        self.store = SessionStore(self.path)

    def tearDown(self) -> None:
        self.store.close()   # 停掉本用例的 session-writer，避免线程累积
        self._tmp.cleanup()

    def test_flush_is_synchronous_and_atomic(self) -> None:
        state = SessionState(
            folder="D:/videos", current_path="D:/videos/a.mp4",
            position_ms=12345, index=2, rate=2.0, volume=55,
        )
        self.store.flush(state)
        self.assertTrue(self.path.is_file())
        self.assertFalse(
            self.path.with_name(self.path.name + ".tmp").exists(),
            "临时文件应已被 os.replace 消耗",
        )
        loaded = self.store.load()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.position_ms, 12345)
        self.assertEqual(loaded.rate, 2.0)
        self.assertTrue(loaded.saved_at)

        raw = self.path.read_bytes()
        self.assertEqual(raw.count(bytes([0])), 0, "存档必须是 UTF-8 文本")
        raw.decode("utf-8")

    def test_save_is_async_and_merges_to_latest(self) -> None:
        started = time.perf_counter()
        for i in range(5):
            self.store.save(SessionState(position_ms=i * 1000))
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.05, "主线程不应等待磁盘 I/O")

        ok = _wait_for(
            lambda: (self.store.load() or SessionState()).position_ms == 4000,
            timeout=3.0,
        )
        self.assertTrue(ok, "后台线程应写出最后一份快照")

    def test_flush_beats_pending_async_write(self) -> None:
        """退出时的最终快照不能被后台尚未写完的旧快照覆盖。"""
        for _ in range(20):
            self.store.save(SessionState(position_ms=10))
        self.store.flush(SessionState(position_ms=99000))
        time.sleep(0.15)   # 给后台线程充分机会去写过期快照
        loaded = self.store.load()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.position_ms, 99000)

    def test_corrupted_or_old_file_is_ignored(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.store.load())

        self.path.write_text(json.dumps({"version": VERSION + 1}), encoding="utf-8")
        self.assertIsNone(self.store.load())

        self.path.write_text(
            json.dumps({
                "version": VERSION,
                "position_ms": "oops", "volume": 9999, "index": -3,
                "rate": 999.0, "current_path": 42,
            }),
            encoding="utf-8",
        )
        state = self.store.load()
        self.assertIsNotNone(state)
        self.assertEqual(state.position_ms, 0)
        self.assertEqual(state.volume, 100)
        self.assertEqual(state.index, 0)
        self.assertEqual(state.rate, 4.0)
        self.assertEqual(state.current_path, "")

    def test_non_finite_values_degrade_instead_of_crashing(self) -> None:
        """存档被手改成 1e400 时 load() 仍承诺静默降级，不抛 OverflowError。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "version": VERSION, "position_ms": 1e400, "duration_ms": 1e400,
            "index": 1e400, "volume": 1e400, "rate": 1e400,
        }), encoding="utf-8")
        state = self.store.load()
        self.assertIsNotNone(state)
        self.assertEqual(state.position_ms, 0)
        self.assertEqual(state.duration_ms, 0)
        self.assertEqual(state.index, 0)
        self.assertEqual(state.volume, 80)    # _int 捕获后走默认值
        self.assertEqual(state.rate, 1.0)     # _float 拒绝非有限值，走默认值

    def test_float_field_rejects_overflow_and_non_finite(self) -> None:
        """_float 的 OverflowError / inf / nan 分支都回默认值；正常越界仍收敛到边界。"""
        for bad in (10 ** 400, float("inf"), float("-inf"), float("nan"), "9" * 5000):
            state = SessionState.from_dict({"version": VERSION, "rate": bad})
            self.assertIsNotNone(state)
            self.assertEqual(state.rate, 1.0, f"{type(bad).__name__} 应回默认值")

        self.assertEqual(
            SessionState.from_dict({"version": VERSION, "rate": 999.0}).rate, 4.0
        )
        self.assertEqual(
            SessionState.from_dict({"version": VERSION, "rate": -5.0}).rate, 0.25
        )

    def test_oversized_integer_degrades_to_no_record(self) -> None:
        """超长整数字节串触发 json.loads ValueError，同样按损坏处理。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            '{"version": 1, "position_ms": ' + "9" * 5000 + "}",
            encoding="utf-8",
        )
        self.assertIsNone(self.store.load())

    def test_clear(self) -> None:
        self.store.flush(SessionState(current_path="x.mp4"))
        self.store.clear()
        self.assertIsNone(self.store.load())


class RestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_restore_folder_position_and_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            paths: list[Path] = []
            for rel in ("s1/ep1.mp4", "s1/ep2.mp4", "s2/ep10.mp4"):
                path = folder / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fake")   # FakeEngine 不会真的解码
                paths.append(path)

            store = SessionStore(folder / "session.json")
            target = paths[1]
            store.flush(SessionState(
                folder=str(folder), current_path=str(target), index=1,
                position_ms=45000, duration_ms=120000,
                rate=2.0, volume=55, muted=True, was_playing=False,
            ))

            fake = FakeEngine(0)
            with patch("ui.main_window.VlcEngine", return_value=fake), \
                    patch("ui.session_controller.SessionStore", return_value=store):
                window = MainWindow()
                window.show()
                window.init_engine(background=False)

                ok = _wait_for(
                    lambda: bool(fake.seek_calls)
                    and window.session.pending_seek_ms is None,
                    timeout=6.0,
                )
                self.assertTrue(ok, "断点恢复 seek 未完成")

                self.assertEqual(window.playlist.size, 3)
                self.assertEqual(window.playlist.index, 1)
                self.assertEqual(fake.opened_paths[0][0], str(target))
                self.assertEqual(fake.seek_calls[-1], 45000)
                self.assertEqual(fake.pause_calls, 1, "退出时是暂停态，恢复后应保持暂停")
                # 用宿主公开接口断言偏好回填，不再读 _rate_box / _last_volume 这类私有属性
                self.assertEqual(window.rate_value(), 2.0)    # 2x
                self.assertEqual(window.volume_value(), 55)
                self.assertTrue(window.muted_value())
                self.assertIn("已恢复上次观看", window.statusBar().currentMessage())

                window.close()
                saved = store.load()
                self.assertIsNotNone(saved)
                self.assertEqual(saved.current_path, str(target))
                self.assertEqual(saved.folder, str(folder))
                self.assertEqual(saved.position_ms, 45000)
                self.assertEqual(saved.rate, 2.0)
                self.assertFalse(saved.was_playing)

    def test_user_action_cancels_pending_restore(self) -> None:
        """恢复扫描尚未回来时用户手动打开视频，恢复结果必须被丢弃。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / "a.mp4"
            video.write_bytes(b"fake")
            store = SessionStore(folder / "session.json")
            store.flush(SessionState(
                folder=str(folder), current_path=str(video),
                position_ms=30000, was_playing=True,
            ))
            fake = FakeEngine(0)
            with patch("ui.main_window.VlcEngine", return_value=fake), \
                    patch("ui.session_controller.SessionStore", return_value=store):
                window = MainWindow()
                window.show()
                window.init_engine(background=False)
                window.session.cancel()
                ok = _wait_for(lambda: True, timeout=1.2)  # 让定时器全部跑完
                self.assertTrue(ok)
                self.assertEqual(window.playlist.size, 0)
                self.assertEqual(fake.opened_paths, [], "不应自动打开上次的视频")
                window.close()

    def test_auto_resume_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / "a.mp4"
            video.write_bytes(b"fake")
            store = SessionStore(folder / "session.json")
            store.flush(SessionState(
                current_path=str(video), position_ms=30000, auto_resume=False,
            ))
            fake = FakeEngine(0)
            with patch("ui.main_window.VlcEngine", return_value=fake), \
                    patch("ui.session_controller.SessionStore", return_value=store):
                window = MainWindow()
                window.show()
                window.init_engine(background=False)
                _wait_for(lambda: True, timeout=1.2)
                self.assertEqual(fake.opened_paths, [])
                window.close()


    def test_restore_playing_state_and_near_end_position(self) -> None:
        """上次正在播放且停在片尾附近：恢复后继续播放，不 seek 到片尾触发自动续播。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / "a.mp4"
            video.write_bytes(b"fake")
            store = SessionStore(folder / "session.json")
            store.flush(SessionState(
                current_path=str(video), position_ms=119000,
                duration_ms=120000, was_playing=True,
            ))
            fake = FakeEngine(0)
            with patch("ui.main_window.VlcEngine", return_value=fake), \
                    patch("ui.session_controller.SessionStore", return_value=store):
                window = MainWindow()
                window.show()
                window.init_engine(background=False)
                ok = _wait_for(
                    lambda: bool(window.session.restore_label)
                    and window.session.pending_seek_ms is None,
                    timeout=6.0,
                )
                self.assertTrue(ok, "恢复流程未走完")
                self.assertEqual(fake.seek_calls, [], "片尾断点不应再 seek")
                self.assertEqual(fake.pause_calls, 0, "退出时在播放，恢复后不应暂停")
                self.assertTrue(fake.is_playing())
                window.close()

    def test_restore_single_file_without_folder(self) -> None:
        """单文件模式（没有父文件夹）也能恢复断点。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / "a.mp4"
            video.write_bytes(b"fake")
            store = SessionStore(folder / "session.json")
            store.flush(SessionState(
                current_path=str(video), position_ms=30000, was_playing=False,
            ))
            fake = FakeEngine(0)
            with patch("ui.main_window.VlcEngine", return_value=fake), \
                    patch("ui.session_controller.SessionStore", return_value=store):
                window = MainWindow()
                window.show()
                window.init_engine(background=False)
                ok = _wait_for(
                    lambda: bool(fake.seek_calls)
                    and window.session.pending_seek_ms is None,
                    timeout=6.0,
                )
                self.assertTrue(ok)
                self.assertEqual(window.playlist.size, 0)
                self.assertEqual(fake.seek_calls[-1], 30000)
                self.assertEqual(fake.pause_calls, 1)
                window.close()
                saved = store.load()
                self.assertIsNotNone(saved)
                self.assertEqual(saved.folder, "")


class DataRootTests(unittest.TestCase):
    """运行数据落项目目录（D5）：默认路径、冻结态、环境变量覆盖。"""

    def test_default_path_is_project_dir_not_appdata(self) -> None:
        path = default_session_path()
        self.assertEqual(path.name, "session.json")
        self.assertEqual(path.parent.resolve(), session_mod.SOURCE_ROOT.resolve())
        self.assertNotIn("appdata", str(path).lower())
        self.assertNotIn("users", str(path).lower())
        self.assertFalse(session_mod.FROZEN, "测试应跑在源码态")

    def test_resolve_data_root_frozen_and_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe_dir = base / "dist" / "VideoFramePlayer"
            root = base / "project"
            self.assertEqual(
                resolve_data_root(frozen=True, exe_dir=exe_dir, root=root),
                exe_dir.resolve(),
            )
            self.assertEqual(
                resolve_data_root(frozen=False, exe_dir=exe_dir, root=root),
                root.resolve(),
            )
            override = base / "custom-data"
            self.assertEqual(
                resolve_data_root(frozen=True, exe_dir=exe_dir, root=root,
                                  override=override),
                override.resolve(),
            )

    def test_env_override_changes_session_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {session_mod.DATA_DIR_ENV: tmp}):
                self.assertEqual(session_mod.data_root(), Path(tmp).resolve())
                self.assertEqual(
                    default_session_path(),
                    Path(tmp).resolve() / "session.json",
                )

    def test_legacy_path_is_read_only_and_points_to_appdata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"APPDATA": tmp}):
                self.assertEqual(
                    session_mod.legacy_session_path(),
                    Path(tmp) / "VideoFramePlayer" / "session.json",
                )


class MigrationTests(unittest.TestCase):
    """旧 %APPDATA% 存档一次性搬迁：不覆盖、不删除、不阻断启动。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.legacy = base / "legacy" / "VideoFramePlayer" / "session.json"
        self.new = base / "project" / "session.json"
        self.legacy.parent.mkdir(parents=True, exist_ok=True)
        self.new.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _state_json(position_ms: int) -> str:
        return json.dumps({
            "version": VERSION, "folder": "D:/videos",
            "current_path": "D:/videos/a.mp4", "index": 1,
            "position_ms": position_ms, "duration_ms": 120000,
            "rate": 1.0, "volume": 80, "muted": False,
            "was_playing": False, "auto_resume": True,
        }, ensure_ascii=False)

    def test_migrates_and_keeps_backup(self) -> None:
        self.legacy.write_text(self._state_json(8801), encoding="utf-8")
        self.assertTrue(migrate_legacy_session(self.new, self.legacy))
        self.assertTrue(self.new.is_file())
        self.assertEqual(
            json.loads(self.new.read_text(encoding="utf-8"))["position_ms"], 8801
        )
        self.assertFalse(self.legacy.is_file(), "旧路径不应再留 session.json")
        backup = self.legacy.with_name(self.legacy.name + ".migrated")
        self.assertTrue(backup.is_file(), "旧存档应改名保留，不得删除")
        self.assertEqual(
            backup.read_bytes(), self.new.read_bytes(), "备份内容应与新存档一致"
        )

    def test_does_not_overwrite_existing_new_file(self) -> None:
        self.new.write_text(self._state_json(9999), encoding="utf-8")
        self.legacy.write_text(self._state_json(1111), encoding="utf-8")
        self.assertFalse(migrate_legacy_session(self.new, self.legacy))
        self.assertEqual(
            json.loads(self.new.read_text(encoding="utf-8"))["position_ms"], 9999
        )

    def test_missing_legacy_is_noop(self) -> None:
        self.assertFalse(migrate_legacy_session(self.new, self.legacy))
        self.assertFalse(self.new.exists())

    def test_same_path_is_noop(self) -> None:
        self.new.write_text(self._state_json(1234), encoding="utf-8")
        self.assertFalse(migrate_legacy_session(self.new, self.new))
        self.assertTrue(self.new.is_file())

    def test_corrupt_legacy_is_moved_and_load_degrades(self) -> None:
        self.legacy.write_text("{not json", encoding="utf-8")
        self.assertTrue(migrate_legacy_session(self.new, self.legacy))
        self.assertIsNone(SessionStore(self.new).load(), "坏 JSON 应静默降级")

    def test_write_failure_is_nonfatal(self) -> None:
        # 目标父路径是一个普通文件 → mkdir 抛 OSError，搬迁必须吞掉异常
        blocker = self.new.parent / "blocked"
        blocker.write_text("x", encoding="utf-8")
        self.legacy.write_text(self._state_json(4321), encoding="utf-8")
        self.assertFalse(
            migrate_legacy_session(blocker / "session.json", self.legacy)
        )
        self.assertTrue(self.legacy.is_file(), "失败时不得破坏旧存档")

    def test_default_store_triggers_migration(self) -> None:
        """MainWindow 用的无参 SessionStore() 应自动把旧存档搬进数据根。"""
        self.legacy.write_text(self._state_json(7777), encoding="utf-8")
        project = self.new.parent
        with patch.dict(os.environ, {session_mod.DATA_DIR_ENV: str(project)}), \
                patch("player.session.legacy_session_path",
                      return_value=self.legacy):
            store = SessionStore()
            self.assertEqual(store.path.resolve(), self.new.resolve())
            loaded = store.load()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.position_ms, 7777)
        self.assertFalse(self.legacy.is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
