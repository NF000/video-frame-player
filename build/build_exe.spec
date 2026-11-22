# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（onedir 模式，libmpv 后端）。

坑点速记：
  1. 必须 64 位 Python + 64 位 libmpv-2.dll，位数不一致会 WinError 193
  2. libmpv-2.dll 整体作为数据文件带上，放 _internal/vendor/mpv/；
     player/mpv_runtime.py 冻结态会同时查 _MEIPASS 与 exe 同级
  3. 强烈建议 onedir：onefile 每次解压 98MB DLL 会显著拖慢启动
  4. console=False 时看不到异常，调试期可临时改成 True
"""
import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent.resolve()   # spec 位于 <项目根>/build/
# 产物目录名的唯一来源是 build/build_const.py：备份、bat 都从这里读，
# 改名只发生在一处（此前多处硬编码不一致，导致 backup 静默失效）。
sys.path.insert(0, str(SPECPATH))
from build_const import OUTPUT_NAME  # noqa: E402

# 打包时复制哪份 libmpv：环境变量 VFP_MPV_LIB_DIR 优先，否则项目 vendor/mpv
# （与 player/mpv_runtime.py 的查找规则保持一致）
MPV = Path(os.environ.get("VFP_MPV_LIB_DIR") or str(ROOT / "vendor" / "mpv"))

datas = [(str(MPV / "libmpv-2.dll"), "vendor/mpv")]
binaries = []
hiddenimports = []   # python-mpv 是随项目源码分发的单文件绑定，无需隐藏导入

# conda 环境的 Python 把部分 C 扩展依赖放在 Library\bin（不在 PATH 里），
# PyInstaller 分析时解析不到，需显式带上；否则 _ctypes / _lzma / _bz2
# 会加载失败（python-mpv 走 ctypes）。
_env_bin = Path(sys.executable).resolve().parent / "Library" / "bin"
for _name in ("ffi-8.dll", "libbz2.dll", "liblzma.dll"):
    _dll = _env_bin / _name
    if _dll.is_file():
        binaries.append((str(_dll), "."))

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 本项目只用 QtWidgets；排除未用的大模块可显著减小体积与打包时间
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D",
        "PySide6.QtCharts", "PySide6.QtDataVisualization",
        "PySide6.QtMultimedia", "PySide6.Qt3DCore",
        "tkinter", "matplotlib", "numpy", "PIL",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=OUTPUT_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,       # UPX 压缩 Qt / libmpv 的 DLL 容易损坏，保持 False
    console=False,   # GUI 程序；调试期改 True 可看到 mpv 报错
    icon=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name=OUTPUT_NAME,
)
