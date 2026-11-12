"""打包前后运行态数据备份 / 恢复的回归测试。

用临时目录模拟「PyInstaller 清空 dist/VideoFramePlayer」这一幕，
确保观看记录和诊断日志不会被重打包弄丢，也不会把陈旧存档放回去。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from build import backup_runtime as backup


class BackupRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dist = self.root / "VideoFramePlayer"
        self.store = self.root / "build-backup"
        self.dist.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _write(path: Path, text: str = "data") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _manifest(self) -> list[str]:
        return json.loads(
            (self.store / backup.MANIFEST_NAME).read_text(encoding="utf-8")
        )["files"]

    def test_backup_copies_session_and_logs(self) -> None:
        self._write(self.dist / "session.json", "progress")
        self._write(self.dist / "session.json.migrated", "legacy")
        self._write(self.dist / "logs" / "app.log", "log")
        self._write(self.dist / "logs" / "app.log.1", "rotated")
        self._write(self.dist / "session.json.tmp", "temp-should-be-skipped")

        count = backup.backup(self.dist, self.store)
        self.assertEqual(count, 4)
        self.assertEqual(sorted(self._manifest()), [
            "logs/app.log", "logs/app.log.1",
            "session.json", "session.json.migrated",
        ])
        self.assertEqual((self.store / "session.json").read_text(), "progress")

    def test_manifest_is_empty_when_no_runtime_data(self) -> None:
        self.assertEqual(backup.backup(self.dist, self.store), 0)
        self.assertEqual(self._manifest(), [])

    def test_restore_after_dist_is_emptied(self) -> None:
        self._write(self.dist / "session.json", "progress")
        self._write(self.dist / "logs" / "app.log", "diagnostic")
        self.assertEqual(backup.backup(self.dist, self.store), 2)
        # 模拟 PyInstaller 清空分发目录后重新生成产物
        for child in self.dist.iterdir():
            if child.is_file():
                child.unlink()
        (self.dist / "logs" / "app.log").unlink()
        (self.dist / "logs").rmdir()
        self._write(self.dist / "VideoFramePlayer.exe", "binary")

        self.assertEqual(backup.restore(self.dist, self.store), 2)
        self.assertEqual((self.dist / "session.json").read_text(), "progress")
        self.assertEqual((self.dist / "logs" / "app.log").read_text(), "diagnostic")

    def test_stale_backup_is_not_restored(self) -> None:
        # 上一轮备份过，但这一轮打包前用户已删掉记录：manifest 必须清空
        self._write(self.dist / "session.json", "old")
        backup.backup(self.dist, self.store)
        (self.dist / "session.json").unlink()
        self.assertEqual(backup.backup(self.dist, self.store), 0)
        self.assertEqual(self._manifest(), [])
        self.assertEqual(backup.restore(self.dist, self.store), 0)
        self.assertFalse((self.dist / "session.json").exists())

    def test_restore_does_not_overwrite_newer_target(self) -> None:
        self._write(self.dist / "session.json", "backup-version")
        backup.backup(self.dist, self.store)
        fresh = self.dist / "session.json"
        fresh.write_text("fresh-progress", encoding="utf-8")
        # 确保比备份新（copy2 保留 mtime，这里显式改 mtime 避免平台精度问题）
        import os
        import time
        os.utime(fresh, (time.time() + 5, time.time() + 5))
        self.assertEqual(backup.restore(self.dist, self.store), 0)
        self.assertEqual(fresh.read_text(), "fresh-progress")

    def test_restore_without_manifest_is_noop(self) -> None:
        self.assertEqual(backup.restore(self.dist, self.store), 0)

    def test_restore_without_dist_dir_is_noop(self) -> None:
        self._write(self.dist / "session.json", "progress")
        backup.backup(self.dist, self.store)
        self.assertEqual(backup.restore(self.root / "missing", self.store), 0)

    def test_manifest_path_traversal_is_ignored(self) -> None:
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / backup.MANIFEST_NAME).write_text(
            json.dumps({"files": ["../evil.json", "session.json"]}),
            encoding="utf-8",
        )
        self._write(self.dist / "session.json", "ok")
        self.assertEqual(backup.restore(self.dist, self.store), 0)
        self.assertFalse((self.root / "evil.json").exists())


if __name__ == "__main__":
    unittest.main()
