"""观看记录与断点恢复：保存节流、异步写盘、启动恢复状态机。

从 ``MainWindow`` 抽出来的第二块（也是最容易出错的一块）：

* 什么时候该写盘（``SavePolicy``）；
* 断点 seek 的两阶段提交/校验（``ResumeFlow``）；
* 后台重建播放列表 → 定位当前集 → 恢复断点 → 收尾提示的整条链路。

宿主（``MainWindow``）与它之间是**单向**依赖：控制器只知道宿主暴露的
几个接口，宿主不需要知道控制器内部状态机怎么走。

宿主接口
--------
``engine`` / ``grid`` / ``current_path``（属性）
``playlist``（``PlaylistController``，需要 ``index`` 与 ``load()``）
``open_path(path, reset_rate)`` / ``apply_preferences(state)``
``notify(text, ms)`` / ``refresh_frame_info()``
``rate_value()`` / ``volume_value()`` / ``muted_value()``

这里不 import 播放引擎、不做 Qt 布局；``QTimer.singleShot`` 只用来把「下一拍」
排回主线程（与原先行为一致）。窗口一旦进入关闭流程，``_closing()`` 为真，
所有排队中的回调直接放弃，不去碰已销毁的控件 / 引擎。
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from player.playlist import PlaylistError, scan_folder
from player.session import SessionState, SessionStore

from .session_flow import SEEK_RETRY_MS, ResumeFlow, SavePolicy
from .timecode import format_clock

logger = logging.getLogger(__name__)


class _ScanBridge(QObject):
    """后台恢复扫描完成后，把 (token, state, items) 送回主线程。"""

    finished = Signal(object)


class SessionController:
    """观看记录的保存 / 恢复 / 断点 seek，全部集中在这里。"""

    def __init__(self, host, store: SessionStore | None = None) -> None:
        self._host = host
        # store 默认在这里构造：测试通过 patch ui.session_controller.SessionStore
        # 注入临时存档，与原先 patch ui.main_window.SessionStore 等价。
        self.store = store if store is not None else SessionStore()
        self.policy = SavePolicy()
        self.flow = ResumeFlow()
        self.folder = ""          # 仅文件夹模式记录；单文件 / 多文件拖拽为空
        self.last_position_ms = 0
        self.last_duration_ms = 0
        self._scan_bridge: _ScanBridge | None = None

    # ---------------- 恢复状态只读视图（供 UI / 测试观察，不暴露 flow） ----------------
    @property
    def pending_seek_ms(self) -> int | None:
        """尚待确认落地的断点位置；None 表示恢复已完成或无断点。"""
        return self.flow.pending_seek_ms

    @property
    def restore_label(self) -> str:
        """断点的可读描述（文件名 @ 时间），恢复完成后仍保留。"""
        return self.flow.label

    # ---------------- 宿主回调（写在这里少一层间接） ----------------
    def mark_dirty(self) -> None:
        """用户动过任何会影响存档的东西（暂停 / 倍速 / 音量 / 切集 / 跳转）。"""
        self.policy.mark_dirty()

    def reset_position(self) -> None:
        """打开了新媒体：位置归零，别把上一个视频的时间写进新存档。"""
        self.last_position_ms = 0
        self.last_duration_ms = 0

    def note_position(self, position_ms: int, duration_ms: int) -> None:
        """主刷新循环每拍同步一次位置，退出时就不用再查引擎。"""
        self.last_position_ms = max(0, int(position_ms))
        self.last_duration_ms = max(0, int(duration_ms))

    def set_folder(self, folder: str) -> None:
        self.folder = folder or ""

    def _closing(self) -> bool:
        """窗口已开始关闭：定时器里排队的活一律不再执行。

        ``QTimer.singleShot`` 排出去的回调没法撤回，窗口关掉之后它们仍会
        触发；此时再去读存档 / 打开视频 / 碰已释放的引擎，既没意义又会在
        Qt 侧报「Signal source has been deleted」。
        """
        try:
            return bool(getattr(self._host, "closing", False))
        except RuntimeError:      # 宿主 C++ 对象已销毁
            return True

    def _engine(self):
        """取引擎；宿主已销毁时返回 None 而不是抛 RuntimeError。"""
        try:
            return self._host.engine
        except RuntimeError:
            return None

    # ---------------- 保存 ----------------
    def snapshot(self) -> SessionState:
        """构造当前会话快照；saved_at 由 SessionStore 填写。"""
        engine = self._engine()
        path = self._host.current_path
        return SessionState(
            folder=self.folder,
            current_path=str(path) if path else "",
            index=max(0, self._host.playlist.index),
            position_ms=max(0, int(self.last_position_ms)),
            duration_ms=max(0, int(self.last_duration_ms)),
            rate=self._host.rate_value(),
            volume=self._host.volume_value(),
            muted=self._host.muted_value(),
            was_playing=bool(engine is not None and engine.is_playing()),
        )

    def save_tick(self) -> None:
        """5 秒节流写盘：判定交给 SavePolicy，这里只投递快照。"""
        if not self.policy.should_save(
            ready=self._engine() is not None,
            has_path=self._host.current_path is not None,
            restore_pending=self.flow.pending_seek_ms is not None,
            position_ms=self.last_position_ms,
        ):
            return
        try:
            self.store.save(self.snapshot())   # 只投递队列，不碰磁盘
            self.policy.mark_saved(self.last_position_ms)
        except Exception as exc:
            logger.warning("保存观看记录失败: %s", exc)

    def save_final(self) -> None:
        """关窗时同步落盘一次最终快照（<1ms），不等后台队列。"""
        engine = self._engine()
        if engine is not None and not engine.is_busy():
            try:
                self.last_position_ms = engine.get_time_ms()
                self.last_duration_ms = engine.get_length_ms()
            except Exception:
                pass   # 用 note_position 缓存值兜底即可
        if engine is None or self._host.current_path is None:
            return
        if self.flow.pending_seek_ms is not None:
            # 恢复还没确认落地，此时写入会把上次的真实进度覆盖成 0 附近
            return
        try:
            self.store.flush(self.snapshot())
        except Exception as exc:
            logger.warning("保存观看记录失败: %s", exc)

    # ---------------- 恢复 ----------------
    def cancel(self) -> None:
        """用户主动打开内容后，放弃尚未完成的启动恢复。"""
        self.flow.cancel()

    def abort(self) -> None:
        """引擎后台任务失败：不再尝试恢复，也不回写可能错误的进度。"""
        self.flow.abort()

    def restore(self) -> None:
        """引擎就绪、界面稳定后调用：读记录 → 后台重建列表 → 打开断点。"""
        if self._closing():
            return
        if self._engine() is None or self.flow.cancelled:
            return
        state = self.store.load()
        if state is None or not state.auto_resume or not state.current_path:
            return
        path = Path(state.current_path)
        if not path.is_file():
            self._host.notify("上次的视频已不存在，已跳过恢复", 6000)
            return

        self._host.apply_preferences(state)
        token = self.flow.next_token()

        if state.folder and Path(state.folder).is_dir():
            # 目录遍历放后台线程：冷盘 / 网络盘 / 数百个视频都不冻结界面
            bridge = _ScanBridge()
            self._scan_bridge = bridge    # 持有引用，防止 QObject 被 GC
            bridge.finished.connect(self._on_restore_scan_done)
            self._host.notify("正在恢复上次的播放列表…", 4000)
            threading.Thread(
                target=self._scan_restore_folder,
                args=(state, token, bridge),
                name="session-restore-scan",
                daemon=True,
            ).start()
        else:
            self._on_restore_scan_done((token, state, None))

    def _scan_restore_folder(self, state, token: int, bridge) -> None:
        """后台线程：只做目录遍历，结果用 Qt 信号送回主线程。"""
        try:
            items = scan_folder(state.folder, recursive=True)
        except PlaylistError as exc:
            logger.warning("恢复播放列表扫描失败: %s", exc)
            items = []
        try:
            bridge.finished.emit((token, state, items))
        except RuntimeError:
            # 控制器 / 桥已被销毁（窗口在扫描途中被关掉）：结果无人接收
            logger.debug("恢复扫描完成时桥已销毁，结果丢弃")

    def _on_restore_scan_done(self, payload) -> None:
        """主线程：拿到扫描结果后一次性填充列表并打开断点。"""
        token, state, items = payload
        if (token != self.flow.token or self.flow.cancelled
                or self._engine() is None):
            return
        # 文件夹还在但视频都没了：退化为单文件恢复
        if items is not None and not items:
            items = None
        self._begin_restore(state, items)

    def _begin_restore(self, state: SessionState, items: list[Path] | None) -> None:
        path = Path(state.current_path)
        self.flow.restoring = True
        try:
            if items:
                # 优先按绝对路径定位当前集；找不到就用存档序号兜底
                target = os.path.normcase(os.path.abspath(state.current_path))
                index = state.index if 0 <= state.index < len(items) else 0
                for i, item in enumerate(items):
                    if os.path.normcase(os.path.abspath(str(item))) == target:
                        index = i
                        break
                self.folder = state.folder
                self._host.playlist.load(items, index, root=state.folder)
            else:
                self.folder = ""
                self._host.open_path(str(path), reset_rate=False)
            # open 是异步的：on_opened 信号一定在本方法返回之后才到主线程
            label = f"{path.name} @ {format_clock(state.position_ms)}"
            self.flow.begin(
                position_ms=state.position_ms,
                was_playing=state.was_playing,
                label=label,
            )
            self._host.notify(f"正在恢复上次观看：{label} …", 4000)
        finally:
            self.flow.restoring = False
        self.mark_dirty()

    def on_media_opened(self) -> bool:
        """引擎打开完成。返回 True 表示正在恢复断点、后续 seek 已接管。"""
        if self._closing() or self.flow.pending_seek_ms is None:
            return False
        # VLC 刚 play() 时可能还没解析出时长，延迟一拍再 seek（不阻塞）
        self.flow.on_media_opened()
        QTimer.singleShot(SEEK_RETRY_MS, self.apply_pending_seek)
        return True

    def apply_pending_seek(self) -> None:
        """断点 seek 的状态机驱动：决策在 ResumeFlow，副作用留在这里。

        VLC 刚起播时 ``set_time()`` 会乐观返回成功、``get_time()`` 也立刻
        报出目标值，随后 demux 真正开始又把位置冲回 0。因此必须「提交 →
        隔一拍校验 → 未落地重试」，且重试次数有限；引擎调用只往后台 worker
        投递任务，主线程不做任何阻塞式引擎调用。
        """
        engine = self._engine()
        if engine is None or self._closing():
            return
        action = self.flow.plan(
            busy=engine.is_busy(),
            length_ms=engine.get_length_ms(),
            seekable=engine.is_playing() or engine.is_paused(),
            actual_ms=engine.get_time_ms(),
        )
        logger.debug(
            "恢复 seek 决策: action=%s 第 %d 拍 pending=%s",
            action, self.flow.seek_attempts, self.flow.pending_seek_ms,
        )
        if action == "idle":
            return
        if action in ("retry", "submit"):
            if action == "submit":
                target = self.flow.target(engine.get_length_ms())
                if target > 0:
                    try:
                        engine.set_time_ms(target)
                    except Exception as exc:
                        logger.warning("恢复播放位置失败: %s", exc)
            # 提交与校验必须分两拍；target=0（片尾 / 起点）也要走这一拍
            QTimer.singleShot(SEEK_RETRY_MS, self.apply_pending_seek)
            return

        if self.flow.give_up:
            logger.warning(
                "恢复播放位置未能确认: 目标 %s ms，实际 %d ms",
                self.flow.pending_seek_ms, self.flow.last_actual_ms,
            )
        label = self.flow.label
        was_playing = self.flow.was_playing
        try:
            grid = self._host.grid
            if grid is not None:
                grid.sync_from_time()
            if not was_playing:
                engine.pause()
        except Exception as exc:
            logger.warning("恢复播放状态失败: %s", exc)
        finally:
            self.flow.finish()
            self._host.refresh_frame_info()
            tip = "（继续播放）" if was_playing else "（空格继续播放）"
            self._host.notify(f"已恢复上次观看：{label}{tip}", 8000)
