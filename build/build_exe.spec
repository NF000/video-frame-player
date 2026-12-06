# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（onedir 模式，libmpv 后端）。

坑点速记：
  1. 必须 64 位 Python + 64 位 libmpv-2.dll，位数不一致会 WinError 193
  2. libmpv-2.dll 整体作为数据文件带上，放 _internal/vendor/mpv/；
     player/mpv_runtime.py 冻结态会同时查 _MEIPASS 与 exe 同级
  3. 强烈建议 onedir：onefile 每次解压 99MB DLL 会显著拖慢启动
  4. console=False 时看不到异常，调试期可临时改成 True
  5. excludes 只挡 Python 模块，PySide6 hook 收集的 Qt 二进制家族必须在
     Analysis 之后按名字过滤（见文件下半段），否则 Qml/Quick/Pdf/翻译包
     等死重量每次都会被打进产物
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
# LGPL 合规：libmpv DLL 与 python-mpv 绑定均受 LGPL/GPL 约束，随分发包
# 一并带上官方许可证全文（放在 _internal/licenses/）。
for _lic in ("COPYING.LGPL-2.1", "COPYING.GPL-2.0"):
    _lic_path = ROOT / "licenses" / _lic
    if not _lic_path.is_file():
        raise FileNotFoundError(
            "缺少许可证文本 %s；LGPL 分发必须提供，请先补齐" % _lic_path
        )
    datas.append((str(_lic_path), "licenses"))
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
# ── 打包层瘦身 ────────────────────────────────────────────────────────────
# 上面的 excludes 只挡 Python 模块，PySide6 的 PyInstaller hook 会把 Qt 的
# 整个二进制家族无条件收进来，所以 Qml / Quick / Pdf 等 DLL、翻译包和用
# 不到的插件每次都被打进产物。这里在 Analysis 之后按名字真正剔除。
# 只删二进制与资源，不碰 a.pure / a.scripts，业务代码零影响。
_STALE_QT_DLLS = {
    "qt6quick.dll", "qt6qml.dll", "qt6pdf.dll",
    "qt6qmlmodels.dll", "qt6qmlmeta.dll", "qt6qmlworkerscript.dll",
    "qpdf.dll",  # imageformats 插件：PDF 图像解码，依赖的 Qt6Pdf 已剔除
}
_UNUSED_PLUGIN_DIRS = ("tls", "networkinformation", "iconengines", "generic")


def _norm(name):
    return name.replace("\\", "/")


def _is_stale_qt(name):
    n = _norm(name)
    return n.rsplit("/", 1)[-1].lower() in _STALE_QT_DLLS


def _is_translation(name):
    n = _norm(name)
    return "/translations/" in n and n.lower().endswith(".qm")


def _is_unused_plugin(name):
    n = _norm(name)
    return any("/plugins/" + d + "/" in n for d in _UNUSED_PLUGIN_DIRS)


def _is_unused_network(name):
    n = _norm(name)
    base = n.rsplit("/", 1)[-1].lower()
    # 项目零网络调用：Python ssl + OpenSSL + QtNetwork 全是死重量。
    # _hashlib.pyd 是 libcrypto 的唯一 Python 侧引用，一并删掉后 hashlib
    # 走纯 Python 回退（项目代码未使用 hashlib）。
    return base in {"libcrypto-3-x64.dll", "libssl-3-x64.dll",
                    "qt6network.dll", "_ssl.pyd", "_hashlib.pyd"}


def _prune(toc, label):
    before = len(toc)
    kept = [e for e in toc if not (
        _is_stale_qt(e[0]) or _is_translation(e[0])
        or _is_unused_plugin(e[0]) or _is_unused_network(e[0])
    )]
    print("[slim] %s: %d -> %d" % (label, before, len(kept)))
    return kept


a.binaries = _prune(a.binaries, "binaries")
a.datas = _prune(a.datas, "datas")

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
