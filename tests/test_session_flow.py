"""写盘节流与断点恢复状态机的纯逻辑测试（不需要 Qt / VLC / 磁盘）。

覆盖 ui/session_flow.py：SavePolicy 的节流判定、ResumeFlow 的两阶段 seek
（提交 → 隔一拍校验 → 未落地重试）、片尾断点、取消 / 中止 / 重试耗尽。
"""
from __future__ import annotations

import unittest

from ui.session_flow import (
    MAX_SEEK_RETRIES, RESTORE_TAIL_MS, SAVE_POSITION_EPSILON_MS,
    ResumeFlow, SavePolicy,
)


class SavePolicyTests(unittest.TestCase):
    def test_first_tick_saves_because_dirty(self) -> None:
        policy = SavePolicy()
        self.assertTrue(policy.should_save(
            ready=True, has_path=True, restore_pending=False, position_ms=0,
        ))

    def test_skips_when_position_barely_moved(self) -> None:
        policy = SavePolicy()
        policy.mark_saved(30000)
        self.assertFalse(policy.should_save(
            ready=True, has_path=True, restore_pending=False,
            position_ms=30000 + SAVE_POSITION_EPSILON_MS - 1,
        ))

    def test_saves_when_position_moved_enough(self) -> None:
        policy = SavePolicy()
        policy.mark_saved(30000)
        self.assertTrue(policy.should_save(
            ready=True, has_path=True, restore_pending=False,
            position_ms=30000 + SAVE_POSITION_EPSILON_MS + 1,
        ))

    def test_dirty_forces_save_even_without_movement(self) -> None:
        policy = SavePolicy()
        policy.mark_saved(42000)
        policy.mark_dirty()
        self.assertTrue(policy.should_save(
            ready=True, has_path=True, restore_pending=False, position_ms=42000,
        ))

    def test_never_saves_while_engine_or_path_missing(self) -> None:
        policy = SavePolicy()
        for ready, has_path in ((False, True), (True, False), (False, False)):
            with self.subTest(ready=ready, has_path=has_path):
                self.assertFalse(policy.should_save(
                    ready=ready, has_path=has_path,
                    restore_pending=False, position_ms=999999,
                ))

    def test_never_saves_while_restore_seek_unconfirmed(self) -> None:
        # 恢复未落地时缓存位置还在 0 附近，写盘会覆盖真实进度
        policy = SavePolicy()
        self.assertFalse(policy.should_save(
            ready=True, has_path=True, restore_pending=True, position_ms=0,
        ))

    def test_mark_saved_resets_dirty_and_remembers_position(self) -> None:
        policy = SavePolicy()
        policy.mark_saved(12345)
        self.assertFalse(policy.dirty)
        self.assertEqual(policy.last_saved_pos, 12345)

    def test_negative_position_is_clamped(self) -> None:
        policy = SavePolicy()
        policy.mark_saved(-500)
        self.assertEqual(policy.last_saved_pos, 0)


class ResumeFlowTargetTests(unittest.TestCase):
    def test_middle_position_is_kept(self) -> None:
        flow = ResumeFlow()
        flow.begin(position_ms=60000, was_playing=True, label="x")
        self.assertEqual(flow.target(120000), 60000)

    def test_near_tail_returns_zero(self) -> None:
        flow = ResumeFlow()
        flow.begin(
            position_ms=120000 - RESTORE_TAIL_MS + 1,
            was_playing=True, label="x",
        )
        self.assertEqual(flow.target(120000), 0)

    def test_zero_position_returns_zero(self) -> None:
        flow = ResumeFlow()
        flow.begin(position_ms=0, was_playing=False, label="x")
        self.assertEqual(flow.target(120000), 0)

    def test_unknown_length_keeps_position(self) -> None:
        flow = ResumeFlow()
        flow.begin(position_ms=8000, was_playing=True, label="x")
        self.assertEqual(flow.target(0), 8000)


class ResumeFlowPlanTests(unittest.TestCase):
    def _begin(self, flow: ResumeFlow, position_ms: int = 8000) -> ResumeFlow:
        flow.begin(position_ms=position_ms, was_playing=False, label="ep2 @ 00:08")
        return flow

    def test_idle_without_pending(self) -> None:
        flow = ResumeFlow()
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "idle")

    def test_waits_while_engine_busy(self) -> None:
        flow = self._begin(ResumeFlow())
        self.assertEqual(flow.plan(
            busy=True, length_ms=120000, seekable=True, actual_ms=0,
        ), "retry")
        self.assertEqual(flow.seek_attempts, 1)

    def test_waits_until_length_known(self) -> None:
        flow = self._begin(ResumeFlow())
        self.assertEqual(flow.plan(
            busy=False, length_ms=0, seekable=True, actual_ms=0,
        ), "retry")
        self.assertFalse(flow.seek_submitted)

    def test_waits_until_seekable(self) -> None:
        flow = self._begin(ResumeFlow())
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=False, actual_ms=0,
        ), "retry")

    def test_submit_then_confirm_finishes(self) -> None:
        flow = self._begin(ResumeFlow())
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "submit")
        self.assertTrue(flow.seek_submitted)
        self.assertEqual(flow.target(120000), 8000)
        # 隔一拍校验：位置真的落地了
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=8000,
        ), "finish")
        self.assertEqual(flow.last_actual_ms, 8000)
        flow.finish()
        self.assertIsNone(flow.pending_seek_ms)

    def test_submit_then_vlc_resets_position_retries(self) -> None:
        # VLC 乐观 set_time 后把位置冲回 0：必须重新提交一轮，不能同拍判成功
        flow = self._begin(ResumeFlow())
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "submit")
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "retry")
        self.assertFalse(flow.seek_submitted)
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "submit")
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=8000,
        ), "finish")

    def test_near_tail_finishes_without_seek(self) -> None:
        flow = self._begin(ResumeFlow(), position_ms=120000 - 500)
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "submit")
        self.assertEqual(flow.target(120000), 0)
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "finish")

    def test_gives_up_after_max_retries(self) -> None:
        flow = self._begin(ResumeFlow(max_retries=2))
        actions = []
        for _ in range(8):
            actions.append(flow.plan(
                busy=False, length_ms=120000, seekable=True, actual_ms=0,
            ))
            if actions[-1] == "finish":
                break
        self.assertEqual(actions[-1], "finish")
        self.assertTrue(flow.give_up)
        self.assertIn("retry", actions)

    def test_busy_retry_is_bounded(self) -> None:
        flow = self._begin(ResumeFlow(max_retries=3))
        actions = [
            flow.plan(busy=True, length_ms=120000, seekable=True, actual_ms=0)
            for _ in range(5)
        ]
        self.assertEqual(actions[:2], ["retry", "retry"])
        self.assertEqual(actions[2], "finish")

    def test_cancel_and_abort_clear_pending(self) -> None:
        flow = self._begin(ResumeFlow())
        flow.cancel()
        self.assertIsNone(flow.pending_seek_ms)
        self.assertTrue(flow.cancelled)
        self.assertEqual(flow.plan(
            busy=False, length_ms=120000, seekable=True, actual_ms=0,
        ), "idle")

        other = self._begin(ResumeFlow())
        other.abort()
        self.assertIsNone(other.pending_seek_ms)
        self.assertFalse(other.cancelled)

    def test_on_media_opened_keeps_pending_but_resets_phase(self) -> None:
        flow = self._begin(ResumeFlow())
        flow.seek_attempts = 9
        flow.seek_submitted = True
        flow.on_media_opened()
        self.assertEqual(flow.pending_seek_ms, 8000)
        self.assertEqual(flow.seek_attempts, 0)
        self.assertFalse(flow.seek_submitted)

    def test_token_increments_for_async_scan(self) -> None:
        flow = ResumeFlow()
        self.assertEqual(flow.next_token(), 1)
        self.assertEqual(flow.next_token(), 2)
        self.assertEqual(flow.token, 2)

    def test_defaults_are_bounded(self) -> None:
        self.assertLessEqual(MAX_SEEK_RETRIES * 200, 3000)


if __name__ == "__main__":
    unittest.main()
