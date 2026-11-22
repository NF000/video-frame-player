"""帧网格：基于 mpv 原生 frame-step / frame-back-step 的单帧步进。

早期 VLC 引擎只有 ``next_frame()``，后退一帧只能靠
``frame_index × (1000/fps)`` 的时间网格 seek 模拟，VFR / 长 GOP 视频会
落到相邻关键帧。迁移到 libmpv 后 ``frame-back-step`` 是原生命令，
这里只保留帧序号与 fps 校准（UI 状态栏显示用），后退改走原生命令。

对外接口保持不变，UI 与播放列表控制器无需改动。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

DEFAULT_FPS = 30.0


class FrameGrid:
    """维护帧序号、fps 校准，并调用引擎的原生单帧步进命令。"""

    def __init__(self, engine) -> None:
        self._engine = engine
        self._fps = DEFAULT_FPS
        self._index = 0
        self._assumed_fps = True

    @property
    def fps(self) -> float:
        return self._fps

    @property
    def frame_ms(self) -> float:
        return 1000.0 / self._fps

    @property
    def index(self) -> int:
        return self._index

    @property
    def is_assumed_fps(self) -> bool:
        """True 表示还没拿到媒体真实帧率，UI 应定时重试 refresh()。"""
        return self._assumed_fps

    def reset(self) -> None:
        """打开新视频时调用。"""
        self._fps = DEFAULT_FPS
        self._index = 0
        self._assumed_fps = True
        self.refresh()

    def refresh(self) -> None:
        """重新读取真实 fps；取不到时保留兜底值并标记，供 UI 定时重试。"""
        fps = self._engine.get_fps()
        if fps > 0:
            self._fps = fps
            self._assumed_fps = False
            self.sync_from_time()
        else:
            self._assumed_fps = True

    def sync_from_time(self) -> None:
        """拖拽进度条 / 跳转之后，按当前时间重建帧序号。"""
        try:
            current = self._engine.get_time_ms()
        except Exception:
            current = 0
        self._index = max(0, round(current / self.frame_ms))

    def step_forward(self) -> bool:
        """右键：单帧前进。仅暂停态生效；返回是否真的执行了。"""
        if not self._engine.is_paused():
            return False
        try:
            self._engine.next_frame()
        except Exception as exc:
            logger.warning("前进一帧失败: %s", exc)
            return False
        self._index += 1
        return True

    def step_backward(self) -> bool:
        """左键：单帧后退，走 mpv 原生 frame-back-step。仅暂停态生效。"""
        if not self._engine.is_paused() or self._index <= 0:
            return False
        try:
            self._engine.previous_frame()
        except Exception as exc:
            # 命令失败时不能把帧序号先减掉，否则显示与真实位置会永久错一格
            logger.warning("后退一帧失败: %s", exc)
            return False
        self._index -= 1
        return True
