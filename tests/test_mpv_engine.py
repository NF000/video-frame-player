"""MpvEngine 契约测试：用假 mpv 模块，验证与 VlcEngine 完全一致的对外行为。

重点验证：
* 主线程零 mpv 调用（异步队列 + 状态快照）；
* heavy 任务的 busy 语义、结束事件标志；
* mpv 独有的 frame-back-step 确实投递原生命令。
"""
from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from player import mpv_engine
from player.engine import EngineError


class FakePlayer:
    def __init__(self, wid: int) -> None:
        self.wid = wid
        self.props = {
            "time-pos": 0.0,
            "duration": 10.0,
            "pause": True,
            "idle-active": False,
            "eof-reached": False,
            "container-fps": 30.0,
            "speed": 1.0,
            "volume": 80,
            "mute": False,
        }
        self.commands: list[tuple] = []
        self.played: str | None = None
        self.hooks: dict[str, object] = {}
        self.terminated = False

    def __setitem__(self, key: str, value) -> None:
        self.props[key] = value

    def __getitem__(self, key: str):
        return self.props[key]

    def __getattr__(self, name: str):
        # python-mpv 把 player.time_pos 映射到 "time-pos"；替身照做
        props = self.__dict__.get("props", {})
        key = name.replace("_", "-")
        if key in props:
            return props[key]
        raise AttributeError(name)

    def event_callback(self, *event_types):
        def register(callback):
            for name in event_types:
                self.hooks[name] = callback
            callback.unregister_mpv_events = lambda: None
            return callback
        return register

    def play(self, path: str) -> None:
        self.played = path

    def command(self, *args) -> None:
        self.commands.append(args)

    def terminate(self) -> None:
        self.terminated = True


class FakeMpvModule:
    def __init__(self) -> None:
        self.instances: list[FakePlayer] = []

    def MPV(self, **opts) -> FakePlayer:
        player = FakePlayer(opts.get("wid", 0))
        self.instances.append(player)
        return player


class MpvEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.video = Path(self._tmp.name) / "clip.mp4"
        self.video.write_bytes(b"")
        self._fake = FakeMpvModule()
        self._modules = patch.dict(
            sys.modules, {"player._vendor.mpv": self._fake}
        )
        self._modules.start()
        with patch(
            "player.mpv_runtime.prepare",
            return_value=Path("fake-mpv"),
        ):
            self.engine = mpv_engine.MpvEngine(4242)
        self.player = self._fake.instances[-1]

    def tearDown(self) -> None:
        if not self.engine._closed:
            self.engine.release()
        self.engine._worker.join(timeout=2)
        self._modules.stop()
        self._tmp.cleanup()

    def _drain(self) -> None:
        self.engine._tasks.join()

    def test_wid_passed_to_mpv(self) -> None:
        self.assertEqual(self.player.wid, 4242)

    def test_open_is_heavy_and_reports_when_done(self) -> None:
        opened: list[str] = []
        self.engine.set_callbacks(on_opened=lambda: opened.append("ok"))
        self.engine.open(str(self.video), rate=1.5, volume=60, muted=True)
        self.assertTrue(self.engine.is_busy())
        self._drain()
        self.assertFalse(self.engine.is_busy())
        self.assertEqual(opened, ["ok"])
        self.assertEqual(self.player.played, str(self.video.resolve()))
        self.assertEqual(self.player.props["speed"], 1.5)
        self.assertEqual(self.player.props["volume"], 60)
        self.assertTrue(self.player.props["mute"])
        self.assertFalse(self.player.props["pause"])
        self.assertEqual(self.engine.get_length_ms(), 10000)
        self.assertEqual(self.engine.get_fps(), 30.0)

    def test_pause_play_and_toggle(self) -> None:
        self.engine.open(str(self.video))
        self._drain()
        self.engine.pause()
        self._drain()
        self.assertTrue(self.player.props["pause"])
        self.engine.play()
        self._drain()
        self.assertFalse(self.player.props["pause"])
        self.engine.toggle_pause()
        self._drain()
        self.assertTrue(self.player.props["pause"])

    def test_native_frame_step_commands(self) -> None:
        self.engine.next_frame()
        self.engine.previous_frame()
        self._drain()
        self.assertIn(("frame-step",), self.player.commands)
        self.assertIn(("frame-back-step",), self.player.commands)

    def test_seek_uses_exact_absolute(self) -> None:
        self.engine.open(str(self.video))
        self._drain()
        self.engine.set_time_ms(3500)
        self._drain()
        self.assertIn(("seek", 3.5, "absolute", "exact"), self.player.commands)

    def test_replay_seeks_to_zero(self) -> None:
        self.engine.open(str(self.video))
        self._drain()
        self.engine.replay()
        self._drain()
        self.assertIn(("seek", 0.0, "absolute", "exact"), self.player.commands)
        self.assertFalse(self.engine.is_end_reached())

    def test_end_event_sets_flag_and_forwards(self) -> None:
        seen: list[object] = []
        self.engine.set_end_reached_callback(seen.append)
        hook = self.player.hooks["end-file"]

        class Event:
            def as_dict(self):
                return {"reason": "eof"}

        hook(Event())
        self.assertTrue(self.engine.is_end_reached())
        self.assertEqual(len(seen), 1)

    def test_release_terminates_and_rejects_new_tasks(self) -> None:
        self.engine.release()
        self.engine._worker.join(timeout=2)
        self.assertTrue(self.player.terminated)
        self.engine.play()
        self._drain()
        self.assertEqual(self.player.props["pause"], True)

    def test_invalid_file_and_suffix_rejected(self) -> None:
        with self.assertRaises(EngineError):
            self.engine.open(self.video.parent / "missing.mp4")
        other = self.video.parent / "clip.mov"
        other.write_bytes(b"")
        with self.assertRaises(EngineError):
            self.engine.open(other)


if __name__ == "__main__":
    unittest.main()
