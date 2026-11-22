"""播放列表控制：列表数据、列表 UI 同步、切集、播完自动续播。

从 ``MainWindow`` 抽出来的第一块：所有「跟着播放列表走」的逻辑。抽出来的
理由不是文件太长，而是这块有一组**必须成对维护的状态**（``expect_end`` /
``advancing``）——它们和「播完自动切下一集」的时序强相关，散在一个 1000 行
窗口类里很容易被后来的改动改坏。

宿主（``MainWindow``）只需提供三件能力：

* ``open_path(path, reset_rate=False)`` —— 把一个视频交给引擎；
* ``notify(text, ms)`` —— 状态栏提示；
* ``set_window_title(media)`` —— 标题里带上「第几集/共几集」。

本模块不 import 播放引擎、不读磁盘、不做 Qt 布局以外的事。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtWidgets import QListWidget

from player.playlist import Playlist, natural_key

logger = logging.getLogger(__name__)


class PlaylistController:
    """播放列表 + 列表控件 + 自动续播状态机。"""

    def __init__(self, list_widget: QListWidget, host) -> None:
        self._list = list_widget
        self._host = host
        self._playlist = Playlist()
        self._highlighted_row = -1
        self._expect_end = False   # True 表示当前视频允许「播完自动续播」
        self._advancing = True     # 防止 Ended 被连续 tick 重复消费

    # ---------------- 只读访问 ----------------
    @property
    def items(self) -> list[Path]:
        return self._playlist.items

    @property
    def size(self) -> int:
        return self._playlist.size

    @property
    def index(self) -> int:
        return self._playlist.index

    @property
    def root(self) -> Path | None:
        return self._playlist.root

    def current(self) -> Path | None:
        return self._playlist.current()

    def rel_name(self, path: Path) -> str:
        return self._playlist.rel_name(path)

    # ---------------- 载入 ----------------
    def load(
        self,
        items: list[Path],
        start: int = 0,
        root: str | Path | None = None,
    ) -> None:
        """载入列表并刷新 UI，立即播放 ``start`` 项。"""
        self._playlist.load(items, start, root=root)
        self.refresh()
        if self._playlist.size:
            self.play_at(self._playlist.index)

    def load_files(self, files: list[Path], start: int = 0) -> None:
        """把一组拖入的视频按自然顺序组成列表（多文件拖拽）。"""
        if not files:
            return
        root = common_root(files)
        ordered = sorted(files, key=lambda p: natural_key(p, root))
        self.load(ordered, start, root=root)

    def clear(self) -> None:
        self._playlist.clear()
        self.refresh()

    # ---------------- 切集 ----------------
    def play_at(self, index: int) -> None:
        """播放指定序号，并同步高亮与窗口标题。"""
        path = self._playlist.set_index(index)
        if path is None:
            return
        self.mark_opening()
        self._host.open_path(str(path), reset_rate=False)
        self.highlight()
        if self._playlist.size:
            display = self._playlist.rel_name(path)
            self._host.set_window_title(
                f"[{self._playlist.index + 1}/{self._playlist.size}] {display}"
            )

    def play_next(self, auto: bool = False) -> None:
        """切下一个；auto=True 表示由「播完自动续播」触发。"""
        if not self._playlist.has_next():
            if auto:
                self._expect_end = False
                self._host.notify("播放列表已播完", 4000)
            return
        self._playlist.next()
        self.play_at(self._playlist.index)
        if not auto:
            self._host.notify("下一个视频", 1500)

    def play_previous(self) -> None:
        if not self._playlist.has_previous():
            self._host.notify("已经是第一个", 1500)
            return
        self._playlist.previous()
        self.play_at(self._playlist.index)
        self._host.notify("上一个视频", 1500)

    def play_double_clicked(self, row: int) -> None:
        self.play_at(row)

    # ---------------- 自动续播 ----------------
    def mark_opening(self) -> None:
        """提交打开一个视频：允许续播，并等它真的离开 Ended 状态。"""
        self._expect_end = True
        self._advancing = True

    def mark_media_opened(self) -> None:
        """引擎通知「新视频已就绪」。"""
        self._advancing = True

    def mark_stopped(self) -> None:
        """手动停止：不触发自动续播。"""
        self._expect_end = False
        self._advancing = True

    def mark_replay(self) -> None:
        """从头重播：允许续播，但在状态离开 Ended 前不许再次自动切集。"""
        self._expect_end = True
        self._advancing = True

    def try_auto_advance(self, engine) -> None:
        """播完自动切下一个。

        200ms 轮询与引擎结束事件都汇聚到这里：Ended 只消费一次，
        新视频离开 Ended 后才解锁，避免连续 tick 连跳多个视频。
        """
        if engine is None or engine.is_busy():
            return
        if not engine.is_end_reached():
            self._advancing = False
            return
        if self._expect_end and not self._advancing:
            self._advancing = True
            self.play_next(auto=True)

    # ---------------- 列表 UI ----------------
    def refresh(self) -> None:
        """重建列表显示并高亮当前项（纯 UI，无引擎调用）。"""
        items = self._playlist.items
        # 批量插入 + 暂停绘制/信号：逐条 addItem 在数百项时会反复触发布局计算
        self._list.setUpdatesEnabled(False)
        blocked = self._list.blockSignals(True)
        try:
            self._list.clear()
            self._list.addItems(
                [f"{i + 1}. {self._playlist.rel_name(p)}"
                 for i, p in enumerate(items)]
            )
            for i, path in enumerate(items):
                item = self._list.item(i)
                if item is not None:
                    item.setToolTip(str(path))
        finally:
            self._list.blockSignals(blocked)
            self._list.setUpdatesEnabled(True)
        self._highlighted_row = -1
        self.highlight()

    def highlight(self) -> None:
        """只更新当前项高亮：递归目录里视频很多时，切集不必重建整张列表。"""
        previous = self._highlighted_row
        if 0 <= previous < self._list.count():
            old_item = self._list.item(previous)
            if old_item is not None:
                old_font = old_item.font()
                old_font.setBold(False)
                old_item.setFont(old_font)

        row = self._playlist.index
        if 0 <= row < self._list.count():
            self._list.setCurrentRow(row)
            current = self._list.currentItem()
            if current is not None:
                font = current.font()
                font.setBold(True)
                current.setFont(font)
        self._highlighted_row = row


def common_root(files: list[Path]) -> Path | None:
    """多文件拖拽的共同父目录；跨盘符等情况返回 None（退化为按文件名排序）。"""
    try:
        common = Path(os.path.commonpath([str(p) for p in files]))
        return common if common.is_dir() else common.parent
    except (ValueError, OSError):
        return None
