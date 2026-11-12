"""观看记录的纯逻辑：写盘节流 + 断点恢复状态机。

从 ``ui/main_window.py`` 抽出来的两坨最容易出错的状态：
* ``SavePolicy``：5 秒节流判定，决定这一拍要不要投递快照；
* ``ResumeFlow``：断点恢复的两阶段 seek（提交 → 隔一拍校验 → 未落地重试）。

这里**不 import Qt、不碰 libvlc、不读写磁盘**：外部世界（引擎状态、控件、
定时器、信号）全部由 MainWindow 通过参数/回调接进来。好处是这套状态机
可以脱离 GUI 和真实 VLC 做单测，主窗口只留 UI 胶水。

背景（为什么必须有「隔一拍校验」）：VLC 刚起播时 ``set_time()`` 会乐观
返回成功、``get_time()`` 也立刻报出目标值，但随后 demux 真正开始又把位置
冲回 0。同拍判定会得到「已恢复」的假阳性，因此提交与校验必须分开两拍。
"""
from __future__ import annotations

from dataclasses import dataclass

SAVE_INTERVAL_MS = 5000        # 播放期间节流写盘间隔
SAVE_POSITION_EPSILON_MS = 1000  # 位置变化不足 1 秒且无其它改动时跳过写盘
RESTORE_DELAY_MS = 400         # 引擎就绪后再延迟恢复，避开启动首帧
SEEK_RETRY_MS = 200            # 等 VLC 起播 / 确认 seek 的重试间隔
MAX_SEEK_RETRIES = 15          # 最多等 3 秒，绝不无限等
SEEK_TOLERANCE_MS = 1500       # 判定断点是否真正落地的容差
RESTORE_TAIL_MS = 2000         # 断点太靠近片尾时从头播，避免恢复即自动续播


@dataclass
class SavePolicy:
    """5 秒节流：位置没明显变化且无其它改动就跳过写盘。

    ``dirty`` 由所有用户操作（暂停、倍速、音量、切集、拖拽…）置位，
    表示「就算位置没变也要存一份」。
    """

    epsilon_ms: int = SAVE_POSITION_EPSILON_MS
    dirty: bool = True
    last_saved_pos: int = -1

    def mark_dirty(self) -> None:
        self.dirty = True

    def should_save(
        self, *, ready: bool, has_path: bool,
        restore_pending: bool, position_ms: int,
    ) -> bool:
        """是否该投递一份快照；恢复未确认时必须返回 False。

        恢复流程尚未确认断点落地时，缓存里的位置还在 0 附近，此时写盘会
        把上次的真实进度覆盖掉 —— 这是之前踩过的坑。
        """
        if not ready or not has_path or restore_pending:
            return False
        pos = max(0, int(position_ms))
        if not self.dirty and abs(pos - self.last_saved_pos) < self.epsilon_ms:
            return False
        return True

    def mark_saved(self, position_ms: int) -> None:
        self.last_saved_pos = max(0, int(position_ms))
        self.dirty = False


@dataclass
class ResumeFlow:
    """启动恢复的状态与决策。

    ``plan()`` 只返回动作，不执行任何副作用（除更新自身状态），调用方按
    动作去做引擎调用 / 定时器调度：

    ==========  ==========================================================
    ``idle``    没有待恢复断点（或已被用户取消）
    ``retry``   条件未满足 / 校验失败，隔 ``SEEK_RETRY_MS`` 再问一次
    ``submit``  提交 ``target_ms``（为 0 时不必提交），随后隔一拍再问
    ``finish``  收尾：同步帧网格、按需暂停、提示用户、清状态
    ==========  ==========================================================
    """

    max_retries: int = MAX_SEEK_RETRIES
    tolerance_ms: int = SEEK_TOLERANCE_MS
    tail_ms: int = RESTORE_TAIL_MS

    pending_seek_ms: int | None = None
    seek_submitted: bool = False
    seek_attempts: int = 0
    cancelled: bool = False
    token: int = 0            # 后台扫描结果防串台
    was_playing: bool = False
    label: str = ""
    restoring: bool = False   # 恢复流程内部打开视频时不要触发「取消恢复」
    last_actual_ms: int = 0
    give_up: bool = False     # 重试耗尽，收尾时写一条 WARNING

    # ---------------- 生命周期 ----------------
    def next_token(self) -> int:
        self.token += 1
        return self.token

    def begin(self, *, position_ms: int, was_playing: bool, label: str) -> None:
        """媒体已请求打开，开始等待 on_opened 后的断点 seek。"""
        self.pending_seek_ms = max(0, int(position_ms))
        self.was_playing = bool(was_playing)
        self.label = label
        self.seek_attempts = 0
        self.seek_submitted = False
        self.give_up = False

    def on_media_opened(self) -> None:
        """新视频就绪，重置 seek 阶段计数（保留 pending_seek_ms）。"""
        self.seek_attempts = 0
        self.seek_submitted = False
        self.give_up = False

    def cancel(self) -> None:
        """用户主动打开内容：放弃恢复，但在途扫描结果仍由 token 挡掉。"""
        self.cancelled = True
        self.pending_seek_ms = None
        self.seek_submitted = False
        self.give_up = False

    def abort(self) -> None:
        """引擎后台任务失败：不再尝试恢复，也不写回可能错误的进度。"""
        self.pending_seek_ms = None
        self.seek_submitted = False
        self.give_up = False

    def finish(self) -> None:
        """恢复收尾：清掉 pending，让存档重新允许写入。"""
        self.pending_seek_ms = None
        self.seek_submitted = False
        self.give_up = False

    # ---------------- 决策 ----------------
    def target(self, length_ms: int) -> int:
        """实际要跳到的位置；片尾断点返回 0（从头播）。"""
        pos = int(self.pending_seek_ms or 0)
        if pos <= 0:
            return 0
        length = max(0, int(length_ms))
        if length > 0 and pos >= length - self.tail_ms:
            return 0
        return pos

    def plan(
        self, *, busy: bool, length_ms: int,
        seekable: bool, actual_ms: int,
    ) -> str:
        """根据引擎当前状态给出下一步动作；纯状态计算，无外部调用。"""
        if self.pending_seek_ms is None or self.cancelled:
            return "idle"

        if busy:
            self.seek_attempts += 1
            return "retry" if self.seek_attempts < self.max_retries else "finish"

        target = self.target(length_ms)
        actual = max(0, int(actual_ms))
        self.last_actual_ms = actual

        # 阶段 1：等 VLC 进入可 seek 状态后提交跳转
        if not self.seek_submitted:
            if (length_ms <= 0 or not seekable) \
                    and self.seek_attempts < self.max_retries:
                self.seek_attempts += 1
                return "retry"
            self.seek_submitted = True
            self.seek_attempts += 1
            return "submit"

        # 阶段 2：延迟校验。VLC 若把位置冲回 0，重新提交一轮
        if target > 0 and abs(actual - target) > self.tolerance_ms:
            self.seek_submitted = False
            if self.seek_attempts < self.max_retries:
                self.seek_attempts += 1
                return "retry"
            self.give_up = True
        return "finish"
