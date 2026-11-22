"""播放引擎工厂：UI 侧只认一个符号，实际后端固定为 libmpv。

设计说明
--------
UI（``ui.main_window``）import 的符号名保持历史名 ``VlcEngine``，
实际指向本模块的 ``select_engine`` 工厂。这样测试里
``patch("ui.main_window.VlcEngine")`` 一行都不用改，换内核对
UI / 控制器 / 存档状态机完全透明。

迁移过程中曾用 ``VFP_ENGINE=mpv|vlc`` 做双引擎对比；VLC 后端验证通过后
已删除，环境变量保留为显式入口（设成 vlc 会给出明确提示）。
"""
from __future__ import annotations

import os

from .engine import EngineError

ENV_ENGINE = "VFP_ENGINE"
DEFAULT_ENGINE = "mpv"


def select_engine(video_win_id: int):
    """返回 mpv 引擎实例；显式指定已移除的 vlc 时给出可读提示。"""
    name = os.environ.get(ENV_ENGINE, DEFAULT_ENGINE).strip().lower()
    if name == "mpv":
        from .mpv_engine import MpvEngine
        return MpvEngine(video_win_id)
    if name == "vlc":
        raise EngineError(
            "VLC 后端已在 v0.5.0 移除（冷启动 78 秒 / 143MB 插件目录）。"
            "请去掉 VFP_ENGINE=vlc 设置，使用默认的 mpv 后端。"
        )
    raise EngineError(
        f"未知的播放引擎 {name!r}，仅支持 mpv（设置 {ENV_ENGINE} 环境变量）"
    )
