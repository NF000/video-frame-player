"""播放引擎的线程模型 / 状态快照测试（用假 vlc 模块，不加载真实 libvlc）。

重点验证「UI 主线程零 libvlc 调用」这套架构本身：
任务串行投递、heavy 任务的 busy 标记、状态快照缓存、结束事件标志、
后台任务异常回调、release 后不再接受新任务。
"""
from __future__ import annotations

import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from player.engine import EngineError, VlcEngine


class FakeState:
    NothingSpecial = 0
    Opening = 1
    Buffering = 2
    Playing = 3
    Paused = 4
    Stopped = 5
    Ended = 6
    Error = 7


class FakeEventType:
    MediaPlayerEndReached = 1


class FakeEventManager:
    def __init__(self) -> None:
        self.attached: list[tuple] = []
        self.detached: list[object] = []

    def event_attach(self, event_type, callback) -> None:
        self.attached.append((event_type, callback))

    def event_detach(self, event_type) -> None:
        self.detached.append(event_type)


class FakeMedia:
    def __init__(self, path: str) -> None:
        self.path = path


class FakePlayer:
    def __init__(self) -> None:
        self.time = 0
        self.length = 120000
        self.state = FakeState.NothingSpecial
        self.fps = 25.0
        self.rate = 1.0
        self.volume = 80
        self.muted = False
        self.hwnd = None
        self.media: FakeMedia | None = None
        self.events = FakeEventManager()
        self.released = False

    def set_hwnd(self, value: int) -> None:
        self.hwnd = value

    def event_manager(self) -> FakeEventManager:
        return self.events

    def get_time(self) -> int:
        return self.time

    def get_length(self) -> int:
        return self.length

    def get_state(self):
        return self.state

    def get_fps(self) -> float:
        return self.fps

    def get_rate(self) -> float:
        return self.rate

    def audio_get_volume(self) -> int:
        return self.volume

    def audio_get_mute(self) -> int:
        return int(self.muted)

    def set_media(self, media) -> None:
        self.media = media

    def set_time(self, ms: int) -> None:
        self.time = int(ms)

    def set_rate(self, rate: float) -> None:
        self.rate = float(rate)

    def audio_set_volume(self, volume: int) -> None:
        self.volume = int(volume)

    def audio_set_mute(self, muted: bool) -> None:
        self.muted = bool(muted)

    def play(self) -> None:
        self.state = FakeState.Playing

    def set_pause(self, value: int) -> None:
        self.state = FakeState.Paused if value else FakeState.Playing

    def pause(self) -> None:
        self.state = (
            FakeState.Paused if self.state == FakeState.Playing
            else FakeState.Playing
        )

    def next_frame(self) -> None:
        self.time += 40

    def stop(self) -> None:
        self.state = FakeState.Stopped
        self.time = 0

    def release(self) -> None:
        self.released = True


class FakeInstance:
    def __init__(self, *args) -> None:
        self.args = args
        self.player = FakePlayer()
        self.released = False

    def media_player_new(self) -> FakePlayer:
        return self.player

    def media_new_path(self, path: str) -> FakeMedia:
        return FakeMedia(path)

    def release(self) -> None:
        self.released = True


def make_fake_vlc() -> types.ModuleType:
    module = types.ModuleType("vlc")
    module.State = FakeState
    module.EventType = FakeEventType
    module.Instance = FakeInstance
    return module


class VlcEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.video = Path(self._tmp.name) / "clip.mp4"
        self.video.write_bytes(b"")
        self._modules = patch.dict(sys.modules, {"vlc": make_fake_vlc()})
        self._modules.start()
        with patch(
            "player.vlc_runtime.prepare",
            return_value=(Path("fake"), Path("fake/plugins")),
        ):
            self.engine = VlcEngine(4242)
        self.player = self.engine._player

    def tearDown(self) -> None:
        if not self.engine._closed:
            self.engine.release()
        self.engine._worker.join(timeout=2)
        self._modules.stop()
        self._tmp.cleanup()

    def _drain(self) -> None:
        """等后台队列排空（所有任务都会 task_done）。"""
        self.engine._tasks.join()

    def test_hwnd_is_passed_to_libvlc(self) -> None:
        self.assertEqual(self.player.hwnd, 4242)

    def test_initial_snapshot_is_empty(self) -> None:
        self.assertEqual(self.engine.get_time_ms(), 0)
        # worker 每 50ms 采样一次，长度可能已经是假引擎的 120000
        self.assertIn(self.engine.get_length_ms(), (0, 120000))
        self.assertFalse(self.engine.is_playing())
        self.assertFalse(self.engine.is_paused())

    def test_open_is_heavy_and_reports_when_done(self) -> None:
        opened: list[str] = []
        self.engine.set_callbacks(on_opened=lambda: opened.append("ok"))
        self.engine.open(str(self.video))
        self.assertTrue(self.engine.is_busy())
        self._drain()
        self.assertFalse(self.engine.is_busy())
        self.assertEqual(opened, ["ok"])
        self.assertEqual(self.engine.get_length_ms(), 120000)
        self.assertEqual(self.engine.get_fps(), 25.0)
        self.assertIsInstance(self.player.media, FakeMedia)

    def test_light_control_does_not_set_busy(self) -> None:
        self.engine.set_volume(55)
        self.assertFalse(self.engine.is_busy())
        self._drain()
        self.assertEqual(self.engine.get_volume(), 55)

    def test_busy_flag_tracks_heavy_task(self) -> None:
        gate = threading.Event()
        self.engine._submit(
            lambda: gate.wait(timeout=1.0), label="gate", heavy=True,
        )
        self.assertTrue(self.engine.is_busy())
        gate.set()
        self._drain()
        self.assertFalse(self.engine.is_busy())

    def test_tasks_run_serially_on_one_worker(self) -> None:
        order: list[int] = []
        for i in range(5):
            self.engine._submit(order.append, i, label=f"t{i}")
        self._drain()
        self.assertEqual(order, [0, 1, 2, 3, 4])

    def test_open_rejects_missing_file_synchronously(self) -> None:
        with self.assertRaises(EngineError):
            self.engine.open(str(Path(self._tmp.name) / "missing.mp4"))

    def test_open_rejects_unsupported_suffix(self) -> None:
        other = Path(self._tmp.name) / "notes.txt"
        other.write_bytes(b"")
        with self.assertRaises(EngineError):
            self.engine.open(str(other))

    def test_set_time_clamps_to_length(self) -> None:
        self.engine._do_set_time(999999)
        self.assertEqual(self.player.time, 120000)

    def test_seek_by_keeps_tail_margin(self) -> None:
        self.engine._do_seek_by(999999)
        self.assertLessEqual(self.player.time, 120000 - 1)
        self.assertGreaterEqual(self.player.time, 120000 - 500)

    def test_seek_by_clamps_at_zero(self) -> None:
        self.player.time = 1000
        self.engine._do_seek_by(-999999)
        self.assertEqual(self.player.time, 0)

    def test_end_flag_beats_sampled_state(self) -> None:
        self.engine._end_flag = True
        self.assertTrue(self.engine.is_end_reached())
        self.engine._end_flag = False
        self.player.state = FakeState.Ended
        self.engine._sample_state()
        self.assertTrue(self.engine.is_end_reached())

    def test_end_callback_is_registered_on_worker(self) -> None:
        self.engine.set_end_reached_callback(lambda *_args: None)
        self._drain()
        self.assertEqual(len(self.player.events.attached), 1)
        self.assertEqual(
            self.player.events.attached[0][0],
            FakeEventType.MediaPlayerEndReached,
        )

    def test_background_error_is_forwarded(self) -> None:
        errors: list[str] = []
        self.engine.set_callbacks(on_error=errors.append)

        def boom() -> None:
            raise RuntimeError("broken task")

        self.engine._submit(boom, label="bad-task")
        self._drain()
        self.assertEqual(len(errors), 1)
        self.assertIn("bad-task", errors[0])
        self.assertIn("broken task", errors[0])

    def test_release_ignores_later_submits(self) -> None:
        self.engine.release()
        self._drain()
        self.engine.set_volume(10)
        self.assertEqual(self.player.volume, 80)
        self.assertTrue(self.player.released)
        self.assertTrue(self.engine._instance.released)

    def test_cached_reads_never_touch_libvlc(self) -> None:
        self.engine._closed = True   # 停掉采样，隔离「读缓存」这一行为
        with patch.object(
            self.player, "get_time", side_effect=RuntimeError("must not call"),
        ):
            self.assertEqual(self.engine.get_time_ms(), 0)
            self.assertIn(self.engine.get_length_ms(), (0, 120000))
        self.engine._closed = False  # 交还给 tearDown 正常 release

    def test_toggle_pause_is_reflected_in_next_snapshot(self) -> None:
        self.engine.toggle_pause()
        self._drain()
        self.assertTrue(self.engine.is_playing())
        self.engine.pause()
        self._drain()
        self.assertTrue(self.engine.is_paused())


if __name__ == "__main__":
    unittest.main()
