"""打包前后搬运运行态数据（观看记录 + 诊断日志）。

问题
----
PyInstaller 的 ``COLLECT`` 会先清空 ``dist/VideoFramePlayer/``，而冻结态的
数据根恰好就是这个文件夹（``session.json`` 与 ``logs/app.log`` 都写在里面）。
于是每次重打包都会把用户的观看进度和卡顿诊断日志一起删掉，只能手工备份。

方案
----
``build_exe.bat`` 在调用 PyInstaller **之前**执行 ``backup``，成功后执行
``restore``。备份落在项目内 ``.tmp/build-backup/``（已 gitignore），不写 C 盘。

* 每次备份写一份 ``manifest.json``，只恢复本次真正备份到的文件 —— 避免把
  上一次遗留的陈旧存档放回新产物；
* 恢复时若目标文件比备份更新，则不覆盖（保护用户刚产生的新进度）；
* 只做复制，不删除任何用户数据；备份失败只告警，绝不阻断打包。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST_DIR = ROOT / "dist" / "VideoFramePlayer"
BACKUP_DIR = ROOT / ".tmp" / "build-backup"

SESSION_NAMES = ("session.json", "session.json.migrated")
LOG_DIRNAME = "logs"
LOG_PREFIX = "app.log"
MANIFEST_NAME = "manifest.json"


def _copy_one(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def backup(target: Path | None = None,
           backup_dir: Path | None = None) -> int:
    """备份运行态文件，返回实际备份数量；同时刷新 manifest。"""
    target = DIST_DIR if target is None else Path(target)
    backup_dir = BACKUP_DIR if backup_dir is None else Path(backup_dir)
    saved: list[str] = []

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
    target = DIST_DIR if target is None else Path(target)
    backup_dir = BACKUP_DIR if backup_dir is None else Path(backup_dir)
    manifest = backup_dir / MANIFEST_NAME
    if not manifest.is_file():
        return 0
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
    if action == "backup":
        count = backup()
        print(f"[backup] {count} runtime file(s) saved to {BACKUP_DIR}")
    elif action == "restore":
        count = restore()
        print(f"[restore] {count} runtime file(s) put back into {DIST_DIR}")
    else:
        print("usage: python build/backup_runtime.py backup|restore", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
