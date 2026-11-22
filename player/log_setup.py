"""日志初始化：控制台 + 项目内滚动文件日志。

为什么必须有文件日志
--------------------
打包产物是 ``console=False`` 的 GUI 程序，``stderr`` 没有控制台可去；
原先 ``logging.basicConfig()`` 只装了 StreamHandler，等于运行时所有
WARNING / ERROR 被直接丢弃。真实桌面偶发「未响应」时因此拿不到任何
现场证据，只能靠人肉复现和猜。

这里把日志写到**数据根下**::

    源码运行   <工程根>\\logs\\app.log
    打包 exe   <exe 所在分发文件夹>\\logs\\app.log

符合「运行数据不出项目目录」约定；``VFP_DATA_DIR`` 覆盖时日志跟着走。
``build/backup_runtime.py`` 会在重打包前把 ``logs/`` 一起备份，避免
PyInstaller 清空分发目录时连诊断记录一起删掉。

设计约束：
* 幂等：重复调用不会叠加 handler（e2e 会多次初始化 Qt 应用）；
* 绝不阻断启动：目录不可读 / 只读介质 / 权限不足时退回纯控制台；
* 文件 DEBUG、控制台 INFO，2MB × 3 份滚动，避免刷屏撑爆磁盘。
"""
from __future__ import annotations

import logging
import os
import platform
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import app_meta
from .session import data_root

LOG_DIRNAME = "logs"
LOG_FILENAME = "app.log"
MAX_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 3
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_HANDLER_TAG = "_vfp_handler"


def default_log_path() -> Path:
    """当前数据根下的日志文件路径。"""
    return data_root() / LOG_DIRNAME / LOG_FILENAME


def setup_logging(
    path: Path | None = None,
    *,
    file_level: int = logging.DEBUG,
    console_level: int = logging.INFO,
) -> Path | None:
    """配置 root logger；返回实际日志文件路径，不可用时返回 ``None``。

    ``path`` 仅供测试或特殊部署显式指定，正常启动一律用 ``default_log_path()``。
    """
    root = logging.getLogger()
    # 幂等：先拆掉本模块此前装的 handler，避免重复调用导致每行日志打印多遍
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(logging.DEBUG)

    formatter = logging.Formatter(LOG_FORMAT)
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(console_level)
    console.setFormatter(formatter)
    setattr(console, _HANDLER_TAG, True)
    root.addHandler(console)

    log_path = Path(path) if path is not None else default_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            str(log_path), maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT, encoding="utf-8",
        )
        file_handler.setLevel(file_level)
        file_handler.setFormatter(formatter)
        setattr(file_handler, _HANDLER_TAG, True)
        root.addHandler(file_handler)
        return log_path
    except (OSError, ValueError) as exc:
        # 不能因为写不了日志就不让播放器启动
        logging.getLogger(__name__).warning(
            "文件日志不可用（%s），本轮仅输出到控制台: %s", exc, log_path
        )
        return None


def log_startup_banner() -> None:
    """写一份启动现场：版本、解释器、平台、数据根、关键环境变量。"""
    log = logging.getLogger("vfp.startup")
    log.info("=== %s v%s 启动 ===", app_meta.APP_NAME, app_meta.__version__)
    log.info(
        "Python %s | %s %s | frozen=%s",
        platform.python_version(), platform.system(),
        platform.release(), bool(getattr(sys, "frozen", False)),
    )
    try:
        log.info("数据根: %s", data_root())
        log.info("日志文件: %s", default_log_path())
        log.info("存档文件: %s", data_root() / "session.json")
    except (OSError, ValueError) as exc:
        log.warning("解析数据根失败: %s", exc)
    log.info(
        "VFP_DATA_DIR=%s | VFP_MPV_LIB_DIR=%s | QT_QPA_PLATFORM=%s",
        os.environ.get("VFP_DATA_DIR", "(未设置)"),
        os.environ.get("VFP_MPV_LIB_DIR", "(未设置)"),
        os.environ.get("QT_QPA_PLATFORM", "(未设置)"),
    )
