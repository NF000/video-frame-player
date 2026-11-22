"""Windows 桌面视频逐帧播放器 - 程序入口。

运行：
    conda activate video-player
    python main.py

libmpv 运行时由 player/mpv_runtime.py 在引擎初始化时自动定位，
优先级：环境变量 VFP_MPV_LIB_DIR > 项目 vendor/mpv/（源码态 / 冻结态）。
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication

from player import app_meta, log_setup
from ui.main_window import MainWindow


def main() -> int:
    # 必须先装日志再构造 Qt / libmpv：打包 exe 是 console=False，
    # 没有文件日志的话运行期 WARNING/ERROR 全部石沉大海。
    log_setup.setup_logging()
    log_setup.log_startup_banner()
    try:
        app = QApplication(sys.argv)
        app.setApplicationName(app_meta.APP_NAME)
        app.setApplicationVersion(app_meta.__version__)
        window = MainWindow()
        window.show()
        # 先让 Qt 把窗口真正绘制出来：视频 widget 的原生句柄此时才有效。
        # libmpv 实例创建只需几十毫秒，同步初始化即可，主线程不会卡住。
        app.processEvents()
        window.init_engine()
        return app.exec()
    except Exception as exc:
        logging.exception("程序启动失败")
        print(f"程序启动失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
