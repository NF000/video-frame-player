"""真实 VLC 端到端验证：save 进程写观看记录，restore 进程重启后恢复断点。

这是**手工 e2e 脚本**，文件名不以 ``test_`` 开头，不会被
``python -m unittest discover -s tests`` 收集（它需要真实 VLC 与音频设备）。

用法（两个独立进程，模拟「今天关掉、明天打开」）::

    conda activate video-player
    python tests/e2e/e2e_session.py save
    python tests/e2e/e2e_session.py restore

可用 ``VFP_DATA_DIR`` 指定两轮共享的数据根；默认 ``<工程根>/.tmp/e2e/data``。
脚本会隔离 ``APPDATA``，绝不碰用户真实的旧存档；测试用的 WAV 由代码即时
生成（不入库二进制），VLC 能解码且时间轴正常，用来验证断点而不依赖影片。
"""
from __future__ import annotations

import json
import logging
import math
import os
import struct
import sys
import time
import wave
from pathlib import Path

logging.basicConfig(
    level=logging.DEBUG,
    format="[%(levelname)s] %(name)s: %(message)s",
)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DATA_DIR = Path(
    os.environ.get("VFP_DATA_DIR") or (ROOT / ".tmp" / "e2e" / "data")
).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
os.environ["VFP_DATA_DIR"] = str(DATA_DIR)
os.environ["APPDATA"] = str(DATA_DIR / "_legacy_appdata")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import player.engine as _engine_mod  # noqa: E402
from player.session import default_session_path  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

# 测试媒体是 WAV（VLC 能解码、时间轴正常），临时放行后缀校验
_engine_mod.SUPPORTED_SUFFIXES = _engine_mod.SUPPORTED_SUFFIXES | {".wav"}
# offscreen 下模态框会进入嵌套事件循环卡死脚本，全部降级为 no-op
for _name in ("critical", "warning", "information"):
    try:
        setattr(QMessageBox, _name, staticmethod(lambda *a, **k: None))
    except (TypeError, AttributeError):
        pass

SESSION = default_session_path()


def ensure_tone(path: Path, seconds: int = 14) -> Path:
    """用标准库即时生成一段 440Hz 正弦 WAV，避免把二进制素材放进仓库。"""
    if path.is_file() and path.stat().st_size > 1000:
        return path
    rate = 8000
    frames = bytearray()
    for i in range(rate * seconds):
        sample = int(6000 * math.sin(2 * math.pi * 440 * i / rate))
        frames += struct.pack("<h", sample)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(frames))
    return path


def pump(app: QApplication, ms: int) -> None:
    """驱动 Qt 事件循环（Qt 定时器 / 排队信号都要靠它）。"""
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def make_window(app: QApplication) -> MainWindow:
    window = MainWindow()
    window.show()
    app.processEvents()
    # e2e 脚本用假不了的真实 VLC：保持同步初始化，便于顺序断言保存/恢复。
    # GUI 入口（main.py）走 background=True，绝不阻塞主线程。
    window.init_engine(background=False)
    assert window._engine is not None, "VLC 引擎初始化失败"
    return window


def save() -> int:
    video = ensure_tone(DATA_DIR / "tone.wav")
    # 从「没有记录」开始：写一份版本不符的存档，load() 会静默忽略它
    SESSION.parent.mkdir(parents=True, exist_ok=True)
    SESSION.write_text('{"version": 0}', encoding="utf-8")
    app = QApplication([])
    app.setApplicationName("Windows 桌面视频播放器")
    window = make_window(app)
    pump(app, 500)
    window.open_file(str(video))
    pump(app, 3500)
    engine = window._engine
    length = engine.get_length_ms()
    print(
        f"[save] busy={engine.is_busy()} length={length} "
        f"time={engine.get_time_ms()} playing={engine.is_playing()}",
        flush=True,
    )
    assert length > 10000, "VLC 未解析出时长，端到端前提不成立"
    engine.set_time_ms(8000)
    pump(app, 800)
    engine.pause()
    pump(app, 300)
    pos = engine.get_time_ms()
    print(f"[save] 关窗前位置 = {pos} ms | paused={engine.is_paused()}", flush=True)
    window.close()
    print(f"[save] session.json 已生成 = {SESSION.is_file()}", flush=True)
    print(f"[save] 存档位置 = {SESSION}", flush=True)
    if not SESSION.is_file():
        return 1
    data = json.loads(SESSION.read_text(encoding="utf-8"))
    keys = ("current_path", "position_ms", "duration_ms", "was_playing",
            "auto_resume", "saved_at")
    print("[save] 存档 =", json.dumps(
        {k: data[k] for k in keys}, ensure_ascii=False), flush=True)
    assert abs(data["position_ms"] - pos) < 1500, "存档位置与实际播放位置不符"
    print("[save] SAVE_OK = True", flush=True)
    return 0


def restore() -> int:
    app = QApplication([])
    app.setApplicationName("Windows 桌面视频播放器")
    window = make_window(app)
    pump(app, 5000)
    engine = window._engine
    pos = engine.get_time_ms()
    print(
        f"[restore] time={pos} length={engine.get_length_ms()} "
        f"pending_seek={window._pending_seek_ms} "
        f"playlist={window._playlist.size} paused={engine.is_paused()}",
        flush=True,
    )
    print("[restore] 状态栏 =", window.statusBar().currentMessage(), flush=True)
    ok = 6500 <= pos <= 9500 and window._pending_seek_ms is None
    print("[restore] RESUME_OK =", ok, flush=True)
    window.close()
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("save", "restore"):
        print("用法: python tests/e2e/e2e_session.py save|restore", file=sys.stderr)
        sys.exit(2)
    sys.exit(save() if sys.argv[1] == "save" else restore())
