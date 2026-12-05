"""打包前后搬运运行态数据（观看记录 + 诊断日志）。

问题
----
PyInstaller 的 ``COLLECT`` 会先清空分发目录（当前固定 ``dist/VideoFramePlayer``，
历史上曾用版本化命名；实际名字与解析规则见 ``build/build_const.py``），而冻结态
的数据根恰好就是这个文件夹（``session.json`` 与 ``logs/app.log`` 都写在里面）。
于是每次重打包都会把用户的观看进度和卡顿诊断日志一起删掉，只能手工备份。

方案
----
``build_exe.bat`` 在调用 PyInstaller **之前**执行 ``backup``，成功后执行
``restore``。备份落在项目内 ``.tmp/build-backup/``（已 gitignore），不写 C 盘。

* 每次备份写一份 ``manifest.json``，只恢复本次真正备份到的文件 —— 避免把
  上一次遗留的陈旧存档放回新产物；
* 恢复时若目标文件比备份更新，则不覆盖（保护用户刚产生的新进度）；
* 只做复制，不删除任何用户数据；备份失败即退出（build_exe.bat 收到非 0
  返回码后中止打包）——PyInstaller 会先清空分发目录，此时若还继续，
  用户观看记录与诊断日志就真的丢了，所以这里必须硬失败。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

try:                       # 作为包导入（tests 里 `from build import backup_runtime`）
    from . import build_const
except ImportError:        # 作为脚本运行（`python build/backup_runtime.py`）
    import build_const

ROOT = build_const.PROJECT_ROOT
BACKUP_DIR = ROOT / ".tmp" / "build-backup"

SESSION_NAMES = ("session.json", "session.json.migrated")
LOG_DIRNAME = "logs"
LOG_PREFIX = "app.log"
MANIFEST_NAME = "manifest.json"


def _copy_one(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def resolve_target(target: Path | None) -> Path | None:
    """显式传入就用它；否则按 build_const 的规则解析实际分发目录。

    返回 None 表示「dist 根还不存在」（首次打包的正常情况）——安静跳过，
    但会打印找过的路径，不会像以前那样只报一个 0 就了事。
    ``DistNotFound`` 由调用方处理：那说明目录命名和脚本对不上，必须喊出来。
    """
    if target is not None:
        return Path(target)
    return build_const.try_resolve_dist_dir()


def backup(target: Path | None = None,
           backup_dir: Path | None = None) -> int:
    """备份运行态文件，返回实际备份数量；同时刷新 manifest。"""
    target = resolve_target(target)
    backup_dir = BACKUP_DIR if backup_dir is None else Path(backup_dir)
    saved: list[str] = []

    if target is None:
        print(f"[backup] {build_const.dist_root()} 不存在（尚未打包），"
              "本轮只写出空 manifest")
        target = build_const.DEFAULT_DIST_ROOT / build_const.OUTPUT_NAME
    else:
        print(f"[backup] 源目录: {target}")

    if target.is_dir():
        for name in SESSION_NAMES:
            src = target / name
            if src.is_file():
                _copy_one(src, backup_dir / name)
                saved.append(name)
        logs = target / LOG_DIRNAME
        if logs.is_dir():
            for src in sorted(logs.iterdir()):
                if src.is_file() and src.name.startswith(LOG_PREFIX):
                    rel = f"{LOG_DIRNAME}/{src.name}"
                    _copy_one(src, backup_dir / rel)
                    saved.append(rel)

    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / MANIFEST_NAME).write_text(
        json.dumps({"files": saved}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return len(saved)


def restore(target: Path | None = None,
            backup_dir: Path | None = None) -> int:
    """按 manifest 把运行态文件放回分发目录，返回实际恢复数量。"""
    target = resolve_target(target)
    backup_dir = BACKUP_DIR if backup_dir is None else Path(backup_dir)
    manifest = backup_dir / MANIFEST_NAME
    if not manifest.is_file():
        return 0
    if target is None:
        print("[restore] 未找到分发目录，跳过恢复")
        return 0
    print(f"[restore] 目标目录: {target}")
    try:
        names = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[WARN] manifest unreadable ({exc}), skip restore", file=sys.stderr)
        return 0
    if not names or not target.is_dir():
        return 0

    restored = 0
    for name in names:
        rel = Path(str(name))
        # manifest 由本脚本生成，仍做一次路径校验，防止手改后跳出分发目录
        if rel.is_absolute() or ".." in rel.parts:
            continue
        src = backup_dir / rel
        dest = target / rel
        if not src.is_file():
            continue
        if dest.is_file() and dest.stat().st_mtime >= src.stat().st_mtime:
            continue
        _copy_one(src, dest)
        restored += 1
    return restored


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0] if args else ""
    if action not in ("backup", "restore"):
        print("usage: python build/backup_runtime.py backup|restore", file=sys.stderr)
        return 2
    try:
        if action == "backup":
            count = backup()
            print(f"[backup] {count} runtime file(s) saved to {BACKUP_DIR}")
        else:
            count = restore()
            print(f"[restore] {count} runtime file(s) put back")
    except build_const.DistNotFound as exc:
        # 目录命名和脚本对不上时必须失败退出：静默返回 0 会让「重打包不丢
        # 观看记录」的保险形同虚设，而且构建输出看上去一切正常。
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
