"""播放器核心层：libmpv 运行时定位、播放引擎、帧网格。

注意：本包在 import 时不会加载 libmpv-2.dll，真正加载发生在
``MpvEngine.__init__`` 里（先准备运行时目录，再 import python-mpv）。
"""
__all__ = ["mpv_runtime", "engine", "mpv_engine", "frames"]
