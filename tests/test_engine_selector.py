"""引擎选择器测试：VFP_ENGINE 分派、默认值与错误提示。"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from player import engine_selector
from player.engine import EngineError


class EngineSelectorTests(unittest.TestCase):
    def test_default_backend_is_mpv(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with patch("player.mpv_engine.MpvEngine", return_value="mpv-engine") as ctor:
                self.assertEqual(engine_selector.select_engine(42), "mpv-engine")
        ctor.assert_called_once_with(42)

    def test_removed_vlc_backend_gives_clear_hint(self) -> None:
        with patch.dict(os.environ, {"VFP_ENGINE": "VLC"}):
            with self.assertRaises(EngineError) as ctx:
                engine_selector.select_engine(7)
        self.assertIn("已在 v0.5.0 移除", str(ctx.exception))
        self.assertIn("mpv", str(ctx.exception))

    def test_invalid_backend_reports_allowed_values(self) -> None:
        with patch.dict(os.environ, {"VFP_ENGINE": "ffmpeg"}):
            with self.assertRaises(EngineError) as ctx:
                engine_selector.select_engine(1)
        self.assertIn("仅支持 mpv", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
