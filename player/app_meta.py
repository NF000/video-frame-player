"""应用元信息：版本号与显示名称的唯一来源。

窗口标题、启动日志、README 都引用这里，避免「现在跑的到底是哪一版」
只能靠 exe 时间戳去猜（此前就踩过「改了源码没重打包，新功能没生效」的坑）。
"""
from __future__ import annotations

APP_NAME = "Windows 桌面视频播放器"
__version__ = "0.3.1"


def window_title(media: str = "") -> str:
    """生成窗口标题；有媒体名时前缀显示，始终带上版本号。"""
    base = f"{APP_NAME} v{__version__}"
    return f"{media} - {base}" if media else base
