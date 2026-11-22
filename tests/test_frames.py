"""帧网格：fps 校准、原生单帧前进 / 后退、命令失败回滚的回归测试。

迁移到 libmpv 后后退走引擎原生 ``frame-back-step``，不再靠时间网格
seek 模拟；这组测试锁定帧序号维护与失败行为，不依赖真实 mpv。
"""
from __future__ import annotations

import unittest

from player.frames import DEFAULT_FPS, FrameGrid


class FakeEngine:
    """只实现 FrameGrid 用到的接口。"""

    def __init__(self, fps: float = 30.0, time_ms: int = 0,
                 paused: bool = True) -> None:
        self.fps = fps
        self.time_ms = time_ms
        self.paused = paused
        self.next_frame_calls = 0
        self.previous_frame_calls = 0
        self.fail_step = False

    def is_paused(self) -> bool:
        return self.paused

    def get_fps(self) -> float:
        return self.fps

    def get_time_ms(self) -> int:
        return self.time_ms

    def next_frame(self) -> None:
        if self.fail_step:
            raise RuntimeError("frame-step failed")
        self.next_frame_calls += 1

    def previous_frame(self) -> None:
        if self.fail_step:
            raise RuntimeError("frame-back-step failed")
        self.previous_frame_calls += 1


class FrameGridTests(unittest.TestCase):
    def test_starts_with_assumed_default_fps(self) -> None:
        engine = FakeEngine(fps=0.0)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertTrue(grid.is_assumed_fps)
        self.assertEqual(grid.fps, DEFAULT_FPS)
        self.assertEqual(grid.index, 0)

    def test_refresh_reads_real_fps(self) -> None:
        engine = FakeEngine(fps=25.0, time_ms=0)
        grid = FrameGrid(engine)
        grid.reset()
        grid.refresh()
        self.assertFalse(grid.is_assumed_fps)
        self.assertEqual(grid.fps, 25.0)
        self.assertAlmostEqual(grid.frame_ms, 40.0)

    def test_refresh_keeps_fallback_when_fps_unknown(self) -> None:
        engine = FakeEngine(fps=0.0)
        grid = FrameGrid(engine)
        grid.reset()
        grid._fps = 24.0
        grid.refresh()
        self.assertTrue(grid.is_assumed_fps)
        self.assertEqual(grid.fps, 24.0)

    def test_sync_from_time_rebuilds_index(self) -> None:
        engine = FakeEngine(fps=25.0, time_ms=2000)
        grid = FrameGrid(engine)
        grid.reset()
        grid.sync_from_time()
        self.assertEqual(grid.index, 50)  # 2000 / 40

    def test_sync_rounds_to_nearest_frame(self) -> None:
        engine = FakeEngine(fps=30.0, time_ms=1016)
        grid = FrameGrid(engine)
        grid.reset()
        grid.sync_from_time()
        self.assertEqual(grid.index, 30)

    def test_step_forward_requires_paused(self) -> None:
        engine = FakeEngine(paused=False)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertFalse(grid.step_forward())
        self.assertEqual(engine.next_frame_calls, 0)
        self.assertEqual(grid.index, 0)

    def test_step_forward_uses_native_next_frame(self) -> None:
        engine = FakeEngine(paused=True)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertTrue(grid.step_forward())
        self.assertEqual(engine.next_frame_calls, 1)
        self.assertEqual(grid.index, 1)

    def test_step_backward_uses_native_frame_back_step(self) -> None:
        engine = FakeEngine(fps=25.0, time_ms=2000)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertEqual(grid.index, 50)
        self.assertTrue(grid.step_backward())
        self.assertEqual(engine.previous_frame_calls, 1)
        self.assertEqual(grid.index, 49)

    def test_step_backward_at_first_frame_is_noop(self) -> None:
        engine = FakeEngine(paused=True)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertFalse(grid.step_backward())
        self.assertEqual(engine.previous_frame_calls, 0)
        self.assertEqual(grid.index, 0)

    def test_step_backward_requires_paused(self) -> None:
        engine = FakeEngine(fps=25.0, time_ms=2000, paused=False)
        grid = FrameGrid(engine)
        grid.reset()
        grid.sync_from_time()
        self.assertFalse(grid.step_backward())
        self.assertEqual(engine.previous_frame_calls, 0)

    def test_failed_back_step_does_not_move_index(self) -> None:
        # 回归：以前先减 _index 再 seek，失败时显示与真实位置会永久错一格
        engine = FakeEngine(fps=25.0, time_ms=2000)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertEqual(grid.index, 50)
        engine.fail_step = True
        self.assertFalse(grid.step_backward())
        self.assertEqual(grid.index, 50)
        engine.fail_step = False
        self.assertTrue(grid.step_backward())
        self.assertEqual(engine.previous_frame_calls, 1)
        self.assertEqual(grid.index, 49)

    def test_reset_clears_index_and_fps(self) -> None:
        engine = FakeEngine(fps=25.0, time_ms=4000)
        grid = FrameGrid(engine)
        grid.reset()
        self.assertEqual(grid.index, 100)
        engine.time_ms = 0
        engine.fps = 0.0
        grid.reset()
        self.assertEqual(grid.index, 0)
        self.assertEqual(grid.fps, DEFAULT_FPS)
        self.assertTrue(grid.is_assumed_fps)


if __name__ == "__main__":
    unittest.main()
