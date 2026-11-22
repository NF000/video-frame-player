"""播放引擎公共契约：异常类型与支持的媒体格式。

v0.5.0 起播放后端切换为 libmpv，原 VlcEngine / vlc_runtime 整套实现
已删除。本模块保留为稳定的 import 路径，供主窗口、测试与 e2e 脚本共用，
避免"换内核"波及 UI 层。
"""
from __future__ import annotations


class EngineError(RuntimeError):
    """播放引擎可预期的错误：文件、运行时、底层调用。"""


SUPPORTED_SUFFIXES = frozenset({".mp4", ".mkv", ".avi"})
