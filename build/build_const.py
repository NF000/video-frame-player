"""打包产物的单一定义源：分发目录名 + 目录解析。

为什么需要这个模块
------------------
产物目录名此前硬编码在三个地方：``build_exe.spec``、``build_exe.bat``、
``backup_runtime.py``。把产物改名成 ``VideoFramePlayer-v0.3.1`` 之后，
backup 仍在找 ``dist/VideoFramePlayer``，报「0 file(s) saved」，
看上去像「本来就没有数据要备份」——实际观看记录会随重打包丢失。
这里让「产物叫什么、怎么找到它」只有一份定义。

v0.5.0 迁移到 libmpv 后，原 ``sync_plugin_cache.py``（修复 VLC 插件 DLL
时间戳）随 VLC 运行时一起删除，产物解析只剩 backup 与 bat 两个调用方。

用法
----
    python build/build_const.py          # 打印解析到的分发目录，失败返回 1
    python build/build_const.py --name   # 打印产物目录名（供 spec 使用）

``build_exe.bat`` 不再自己拼 dist 路径，只调用脚本、由脚本自行解析。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

OUTPUT_NAME = "VideoFramePlayer"
DIST_ENV = "VFP_DIST_DIR"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIST_ROOT = PROJECT_ROOT / "dist"


class DistNotFound(RuntimeError):
    """dist 目录存在，但里面找不到可识别的分发目录。"""


def dist_root(override: str | Path | None = None) -> Path:
    """dist 根目录（通常就是 <项目根>/dist）。"""
    return Path(override) if override is not None else DEFAULT_DIST_ROOT


def candidate_dirs(root: Path) -> list[Path]:
    """dist 下看起来像产物的目录，按修改时间从新到旧。"""
    try:
        children = [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return []
    matched = [p for p in children if p.name.startswith(OUTPUT_NAME)]
    return sorted(matched, key=lambda p: p.stat().st_mtime_ns, reverse=True)


def describe(root: Path) -> str:
    """解析失败时给用户看的搜索说明（把找过哪些地方写清楚）。"""
    cands = candidate_dirs(root)
    lines = [
        f"在 {root} 下找不到分发目录。",
        f"查找顺序：VFP_DIST_DIR 环境变量 -> {root / OUTPUT_NAME}"
        f" -> {root / (OUTPUT_NAME + '*')}（按修改时间取最新）",
    ]
    if cands:
        lines.append("现有候选：" + ", ".join(p.name for p in cands))
    else:
        lines.append(f"{root} 里没有任何以 {OUTPUT_NAME} 开头的目录（还没打包？）")
    return "\n".join(lines)


def resolve_dist_dir(
    name: str | None = None, root: str | Path | None = None,
) -> Path:
    """定位实际分发目录；找不到抛 DistNotFound。

    优先级：
      1. 显式 ``name``（相对 dist 根）；
      2. 环境变量 ``VFP_DIST_DIR``（绝对路径，用于自定义 --distpath）；
      3. ``<dist>/VideoFramePlayer``（与 spec 的默认命名一致）；
      4. ``<dist>/VideoFramePlayer*`` 里 mtime 最新的一个（兼容版本化命名）。
    """
    base = dist_root(root)

    if name:
        path = base / name
        if path.is_dir():
            return path
        raise DistNotFound(f"{path} 不存在。\n{describe(base)}")

    env_dir = os.environ.get(DIST_ENV)
    if env_dir:
        path = Path(env_dir)
        if path.is_dir():
            return path
        raise DistNotFound(
            f"{DIST_ENV}={env_dir} 不是目录。\n{describe(base)}"
        )

    preferred = base / OUTPUT_NAME
    if preferred.is_dir():
        return preferred

    cands = candidate_dirs(base)
    if cands:
        return cands[0]

    raise DistNotFound(describe(base))


def try_resolve_dist_dir(root: str | Path | None = None) -> Path | None:
    """同 ``resolve_dist_dir``，但「dist 根不存在」时返回 None。

    区分两种「没找到」：
      * dist 根不存在 → 还没打包，属于正常情况（返回 None，调用方安静跳过）；
      * dist 根存在但解析不出 → 命名/路径出问题了（抛 DistNotFound，必须喊出来）。
    只用于「默认解析」路径；显式名字走 ``resolve_dist_dir(name=...)``。
    """
    if not os.environ.get(DIST_ENV):
        if not dist_root(root).is_dir():
            return None
    return resolve_dist_dir(root=root)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--name" in args:
        print(OUTPUT_NAME)
        return 0
    try:
        print(resolve_dist_dir())
    except DistNotFound as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
