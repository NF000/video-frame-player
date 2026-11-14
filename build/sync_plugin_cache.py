"""打包后修复 VLC 插件缓存，避免冷启动全量扫描。

问题
----
官方 VLC 便携包的 ``plugins/plugins.dat`` 是与同目录 DLL 的 mtime / size
一一对应的 module bank 缓存。PyInstaller 复制 datas 时会把 360 个插件 DLL
的 mtime 改成打包时刻，而 plugins.dat 被字节原样复制 —— libvlc 启动时逐条
校验发现 ``stale plugins cache: modified ...``，缓存 100% 失效，只能逐个
LoadLibrary 重建 module bank。在 Windows 上这会触发 Defender 对每个
「首次见到」的 DLL 做阻塞式实时扫描，冷启动可达几十秒。

修复
----
打包完成后把目标目录里每个 DLL 的 atime / mtime 同步回 ``vendor/vlc/plugins``
的原值，并确保 plugins.dat 与官方缓存字节一致。这样 CacheLoad 直接命中，
``libvlc_new`` 不再加载全部插件（本机实测 0.315s -> 0.046s），格式支持一个不少。

用法
----
    python build/sync_plugin_cache.py [target_plugins_dir] [source_plugins_dir]

默认目标 = ``dist/VideoFramePlayer/_internal/plugins``，
默认源   = ``vendor/vlc/plugins``。``build_exe.bat`` 已自动调用；手动用别的
``--distpath`` 打包时，把实际目标目录作为第一个参数传进来即可。

所有控制台输出保持 ASCII：cmd 默认用 OEM 代码页，中文会显示成乱码。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "vendor" / "vlc" / "plugins"
DEFAULT_TARGET = ROOT / "dist" / "VideoFramePlayer" / "_internal" / "plugins"
CACHE_NAME = "plugins.dat"


def sync(source: Path | None = None, target: Path | None = None) -> dict:
    """同步时间戳并返回统计；目录不存在时抛 OSError。"""
    source = DEFAULT_SOURCE if source is None else Path(source)
    target = DEFAULT_TARGET if target is None else Path(target)
    if not source.is_dir():
        raise FileNotFoundError(f"source plugins dir not found: {source}")
    if not target.is_dir():
        raise FileNotFoundError(f"target plugins dir not found: {target}")

    result: dict = {"dlls": 0, "missing": [], "cache": ""}

    # 1) 缓存文件必须与生成它的 DLL 集合匹配；打包目录里的可能被改坏。
    src_cache = source / CACHE_NAME
    dst_cache = target / CACHE_NAME
    if src_cache.is_file():
        if (not dst_cache.is_file()
                or dst_cache.read_bytes() != src_cache.read_bytes()):
            shutil.copy2(src_cache, dst_cache)
            result["cache"] = "copied"
        else:
            result["cache"] = "unchanged"
    else:
        # 自定义 VLC 目录可能没有官方缓存：此时同步 mtime 也无加速效果。
        result["cache"] = "missing-source-cache"

    # 2) 只改时间戳，绝不碰 DLL 内容。
    for src in sorted(source.rglob("*.dll")):
        rel = src.relative_to(source)
        dst = target / rel
        if not dst.is_file():
            result["missing"].append(rel.as_posix())
            continue
        st = src.stat()
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        result["dlls"] += 1
    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) > 2:
        print("usage: sync_plugin_cache.py [target_plugins_dir] [source_plugins_dir]",
              file=sys.stderr)
        return 2
    target = Path(args[0]) if args else DEFAULT_TARGET
    source = Path(args[1]) if len(args) > 1 else DEFAULT_SOURCE
    try:
        result = sync(source, target)
    except OSError as exc:
        print(f"[ERROR] plugin cache sync failed: {exc}", file=sys.stderr)
        return 1

    print(f"[sync] restored mtime for {result['dlls']} DLL(s); "
          f"cache={result['cache']}")
    if result["cache"] == "missing-source-cache":
        print("[WARN] source plugins.dat missing; VLC will do a full plugin scan",
              file=sys.stderr)
    if result["missing"]:
        print(f"[WARN] {len(result['missing'])} source DLL(s) absent in target, "
              f"e.g. {result['missing'][0]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
