"""libmpv 运行时定位与加载路径绑定。

核心不变量：prepare() 校验过的 DLL 绝对路径必须传给加载器，
不能让 PATH 上的同名 mpv-2.dll 抢先加载（DLL 名称混淆加固）。
这里用临时假 DLL 验证，不需要真实的 libmpv-2.dll。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from player import mpv_runtime


class PrepareTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dll_dir = Path(self._tmp.name)
        (self.dll_dir / mpv_runtime.DLL_NAME).write_bytes(b"fake")

    def test_binds_validated_absolute_path(self) -> None:
        """校验后把 DLL 绝对路径写入绑定变量，供加载器优先使用。"""
        with patch.dict(os.environ, {
            mpv_runtime.ENV_LIB_DIR: str(self.dll_dir),
            mpv_runtime.ENV_DLL_PATH: "",
        }):
            result = mpv_runtime.prepare()
            bound = os.environ.get(mpv_runtime.ENV_DLL_PATH)

        self.assertEqual(result, self.dll_dir.resolve())
        self.assertEqual(bound, str((self.dll_dir / mpv_runtime.DLL_NAME).resolve()))

    def test_binding_is_absolute(self) -> None:
        """绑定值必须是绝对路径——相对路径会让 CDLL 退回 CWD 查找。"""
        with patch.dict(os.environ, {
            mpv_runtime.ENV_LIB_DIR: str(self.dll_dir),
        }):
            mpv_runtime.prepare()
            bound = os.environ[mpv_runtime.ENV_DLL_PATH]
        self.assertTrue(Path(bound).is_absolute())

    def test_missing_dll_does_not_bind(self) -> None:
        """没有任何候选目录含 DLL 时抛错，且不留下绑定值误导加载器。"""
        empty = self.dll_dir / "empty"
        empty.mkdir()
        with patch.dict(os.environ, {
            mpv_runtime.ENV_LIB_DIR: str(empty),
            mpv_runtime.ENV_DLL_PATH: "",
        }), patch.object(
            mpv_runtime, "_candidate_dirs", return_value=[empty]
        ):
            with self.assertRaises(mpv_runtime.MpvRuntimeNotFound):
                mpv_runtime.prepare()
            self.assertEqual(os.environ.get(mpv_runtime.ENV_DLL_PATH), "")

    def test_explicit_dir_wins_over_source_tree(self) -> None:
        """显式环境变量指定的目录优先于源码树 vendor/mpv。"""
        with patch.dict(os.environ, {
            mpv_runtime.ENV_LIB_DIR: str(self.dll_dir),
        }):
            result = mpv_runtime.prepare()
        self.assertEqual(result, self.dll_dir.resolve())


class LoaderBindingTests(unittest.TestCase):
    def test_vendored_loader_prefers_bound_path(self) -> None:
        """vendored mpv.py 在 Windows 分支优先读 VFP_MPV_DLL_PATH。

        通过读源码断言，避免真正 import mpv 触发 CDLL 加载真实 DLL。
        """
        src = (Path(__file__).resolve().parents[1]
               / "player" / "_vendor" / "mpv.py").read_text(encoding="utf-8")
        self.assertIn("os.environ.get('VFP_MPV_DLL_PATH'", src)
        # 变量判断必须出现在 find_library 循环之前
        env_pos = src.find("VFP_MPV_DLL_PATH")
        find_pos = src.find("ctypes.util.find_library", env_pos)
        self.assertGreater(env_pos, 0)
        self.assertGreater(find_pos, env_pos)


if __name__ == "__main__":
    unittest.main()
