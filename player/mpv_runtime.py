"""libmpv 运行时定位：DLL 查找 + PATH 注入。

python-mpv 在 ``import mpv`` 的瞬间就会用 ctypes.find_library() 找
``libmpv-2.dll``，因此必须**先**把 DLL 目录加进 PATH 再 import。
本模块负责这件事，并给出可读的缺失提示。

查找优先级（与项目"运行数据不出项目目录"约定一致）：
    1. VFP_MPV_LIB_DIR 环境变量（显式覆盖）
    2. 冻结态：exe 所在文件夹/vendor/mpv/
    3. 源码态：工程根/vendor/mpv/
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ENV_LIB_DIR = "VFP_MPV_LIB_DIR"
DLL_NAME = "libmpv-2.dll"


class MpvRuntimeNotFound(RuntimeError):
    """找不到 libmpv DLL。"""


def _candidate_dirs() -> list[Path]:
    dirs: list[Path] = []
    explicit = os.environ.get(ENV_LIB_DIR, "").strip()
    if explicit:
        dirs.append(Path(explicit))
    if getattr(sys, "frozen", False):
        # PyInstaller onedir 把 datas 放进 _internal（即 _MEIPASS），
        # Nuitka onefile 则保留 exe 同级布局；两处都查。
        base = Path(getattr(sys, "_MEIPASS", str(Path(sys.executable).parent)))
        dirs.append(base / "vendor" / "mpv")
        dirs.append(Path(sys.executable).resolve().parent / "vendor" / "mpv")
    else:
        dirs.append(Path(__file__).resolve().parent.parent / "vendor" / "mpv")
    return dirs


def prepare() -> Path:
    """定位 DLL 目录并注入 PATH，返回该目录。失败抛 MpvRuntimeNotFound。"""
    tried: list[str] = []
    for directory in _candidate_dirs():
        directory = directory.resolve()
        tried.append(str(directory))
        if not (directory / DLL_NAME).is_file():
            continue
        path = os.environ.get("PATH", "")
        parts = path.split(os.pathsep)
        if str(directory) not in parts:
            os.environ["PATH"] = str(directory) + os.pathsep + path
        return directory
    raise MpvRuntimeNotFound(
        f"找不到 {DLL_NAME}。已尝试：{', '.join(tried)}。"
        f"请确认 vendor/mpv/{DLL_NAME} 存在，或用 {ENV_LIB_DIR} 指定 DLL 所在目录。"
    )
