"""libmpv 播放引擎：与 VlcEngine 完全一致的对外契约。

继承 VLC 引擎最重要的架构约束：UI 主线程零 libmpv 调用。所有 mpv 属性
读写都发生在唯一的后台 worker 线程，主线程只读加锁的状态快照。

与 VLC 引擎的两处本质区别：
    * 冷启动不再扫描 360 个插件 DLL，实例创建实测约 8ms；
    * ``frame-back-step`` 是 mpv 原生命令，帧后退不再靠时间网格模拟。

对外方法名 / 回调语义 / 异步行为与 VlcEngine 保持一致，因此 UI、
两个控制器、存档恢复状态机与测试替身都不需要改动。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .engine import SUPPORTED_SUFFIXES, EngineError

logger = logging.getLogger(__name__)

SAMPLE_INTERVAL_S = 0.05


class _State:
    """引擎内部状态；UI 只通过 is_* 方法读取，不直接接触这些常量。"""

    Idle = 0
    Playing = 1
    Paused = 2
    Ended = 3
    Error = 4


@dataclass(frozen=True)
class _Snapshot:
    """worker 写、主线程读的状态快照。

    frozen 保证快照一旦发布就不会被就地改写：主线程读到引用后，worker
    只能整体替换，杜绝「读到一半被改」的撕裂。字段集中定义一处，避免
    初始 / 采样 / 开播清零三处各自的 7 字段字面量漂移。
    """

    time_ms: int = 0
    length_ms: int = 0
    state: int = _State.Idle
    fps: float = 0.0
    rate: float = 1.0
    volume: int = 80
    muted: bool = False


class MpvEngine:
    """libmpv 的线程安全封装：后台串行执行 + 状态快照缓存。"""

    def __init__(self, video_win_id: int) -> None:
        t0 = time.perf_counter()
        from . import mpv_runtime

        try:
            self.lib_dir = mpv_runtime.prepare()
        except mpv_runtime.MpvRuntimeNotFound as exc:
            raise EngineError(str(exc)) from exc
        t1 = time.perf_counter()

        try:
            from player._vendor import mpv
        except Exception as exc:
            raise EngineError(f"python-mpv 导入失败: {exc}") from exc
        t2 = time.perf_counter()

        self._mpv_mod = mpv
        self._player = None
        self._on_opened = None
        self._on_error = None
        self._end_cb = None
        self._end_hook = None

        # ---- 状态快照：worker 写、主线程读，锁内不含 mpv 调用 ----
        self._state_lock = threading.Lock()
        self._cached = _Snapshot()
        self._end_flag = False
        self._error_flag = False

        try:
            self._player = mpv.MPV(
                wid=int(video_win_id),
                vo="gpu-next",
                hwdec="no",
                pause=True,
                osc="no",
                input_default_bindings="no",
                input_cursor="no",
                keep_open="yes",
                msg_level="all=warn",
            )
        except Exception as exc:
            raise EngineError(f"libmpv 初始化失败: {exc}") from exc
        t3 = time.perf_counter()

        # mpv 事件线程只置标志 / 转发回调，绝不调用 mpv API（会死锁）。
        try:
            @self._player.event_callback("end-file")
            def _on_end_file(event) -> None:
                reason = ""
                try:
                    reason = str(event.as_dict().get("reason", ""))
                except Exception:
                    try:
                        reason = str(getattr(event.data, "reason", ""))
                    except Exception:
                        pass
                with self._state_lock:
                    if reason == "eof":
                        self._end_flag = True
                    elif reason == "error":
                        self._error_flag = True
                callback = self._end_cb
                if callback is not None:
                    try:
                        callback(event)
                    except Exception:
                        logger.exception("播放结束回调异常")

            self._end_hook = _on_end_file  # 保持引用，防止被 GC
        except Exception as exc:
            logger.warning("注册 mpv 结束事件失败（由快照轮询兜底）: %s", exc)

        # ---- 后台串行任务队列：与 VlcEngine 完全相同的调度语义 ----
        self._tasks: queue.Queue = queue.Queue()
        self._heavy_pending = 0
        self._busy = False
        self._busy_lock = threading.Lock()
        self._closed = False
        self._worker = threading.Thread(
            target=self._work_loop, name="mpv-engine-worker", daemon=True
        )
        self._worker.start()

        logger.info(
            "mpv 引擎构造耗时 [%s]: 定位 %.2fms | import %.2fms | "
            "libmpv 实例 %.2fms | 合计 %.2fms",
            threading.current_thread().name,
            (t1 - t0) * 1000, (t2 - t1) * 1000, (t3 - t2) * 1000,
            (t3 - t0) * 1000,
        )

    # ---------------- 后台任务调度 ----------------
    def set_callbacks(self, on_opened=None, on_error=None) -> None:
        """注入 UI 通知回调。回调在后台线程执行，UI 侧须转成 Qt 信号。"""
        self._on_opened = on_opened
        self._on_error = on_error

    def is_busy(self) -> bool:
        with self._busy_lock:
            return self._busy

    def _snapshot(self) -> _Snapshot:
        """取当前快照引用（frozen，无需拷贝）；锁内不含 mpv 调用。"""
        with self._state_lock:
            return self._cached

    def _prop(self, name: str, default):
        """读 mpv 属性；任何异常都退回默认值，不让快照采样失败。"""
        try:
            value = getattr(self._player, name)
            return default if value is None else value
        except Exception:
            return default

    def _sample_state(self) -> None:
        """worker 线程：采集一份完整状态。异常一律忽略，保留上一份快照。"""
        if self._closed or self._player is None:
            return
        try:
            time_s = float(self._prop("time_pos", 0.0) or 0.0)
            length_s = float(self._prop("duration", 0.0) or 0.0)
            paused = bool(self._prop("pause", True))
            eof = bool(self._prop("eof_reached", False))
            idle = bool(self._prop("idle_active", False))

            with self._state_lock:
                error = self._error_flag
                end = self._end_flag
            if error:
                state = _State.Error
            elif end or eof:
                state = _State.Ended
            elif idle or length_s <= 0:
                state = _State.Idle
            elif paused:
                state = _State.Paused
            else:
                state = _State.Playing

            snap = _Snapshot(
                time_ms=max(0, int(round(time_s * 1000))),
                length_ms=max(0, int(round(length_s * 1000))),
                state=state,
                fps=float(self._prop("container_fps", 0.0) or 0.0),
                rate=float(self._prop("speed", 1.0) or 1.0),
                volume=int(float(self._prop("volume", 0) or 0)),
                muted=bool(self._prop("mute", False)),
            )
        except Exception as exc:
            logger.debug("mpv 状态采样失败: %s", exc)
            return
        with self._state_lock:
            self._cached = snap

    def _submit(self, fn, *args, label: str = "", heavy: bool = False) -> None:
        """把一次 mpv 调用投递到 worker；立即返回。"""
        if self._closed:
            return
        if heavy:
            with self._busy_lock:
                self._heavy_pending += 1
                self._busy = True
        self._tasks.put((fn, args, label, heavy))

    def _work_loop(self) -> None:
        while True:
            try:
                item = self._tasks.get(timeout=SAMPLE_INTERVAL_S)
            except queue.Empty:
                self._sample_state()
                continue
            if item is None:
                self._tasks.task_done()
                break
            fn, args, label, heavy = item
            try:
                fn(*args)
                self._sample_state()
                if label == "open" and self._on_opened is not None:
                    self._on_opened()
            except Exception as exc:
                logger.error("mpv 后台任务 %s 失败: %s", label, exc)
                if self._on_error is not None:
                    try:
                        self._on_error(f"{label} 失败: {exc}")
                    except Exception:
                        logger.exception("错误回调本身异常")
            finally:
                if heavy:
                    with self._busy_lock:
                        self._heavy_pending = max(0, self._heavy_pending - 1)
                        self._busy = self._heavy_pending > 0
                self._tasks.task_done()

    # ---------------- 媒体加载（异步，heavy）----------------
    def open(
        self,
        path: str | Path,
        rate: float = 1.0,
        volume: int = 80,
        muted: bool = False,
    ) -> None:
        file_path = Path(path)
        if not file_path.is_file():
            raise EngineError(f"文件不存在或不是普通文件: {file_path}")
        if file_path.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise EngineError(
                f"不支持的格式 {file_path.suffix!r}，仅支持 mp4 / mkv / avi"
            )
        self._submit(
            self._do_open,
            str(file_path.resolve()),
            float(rate),
            int(volume),
            bool(muted),
            label="open",
            heavy=True,
        )

    def _do_open(self, path: str, rate: float, volume: int, muted: bool) -> None:
        with self._state_lock:
            self._cached = replace(
                self._cached, fps=0.0, time_ms=0, length_ms=0
            )
            self._end_flag = False
            self._error_flag = False
        player = self._player
        player["pause"] = True          # 加载期间保持暂停，首帧就绪后再放开
        player.play(path)
        player["speed"] = float(rate)
        player["volume"] = max(0, min(100, int(volume)))
        player["mute"] = bool(muted)
        player["pause"] = False

    # ---------------- 播放控制（异步，轻量）----------------
    def play(self) -> None:
        self._submit(self._do_play, label="play")

    def _do_play(self) -> None:
        self._player["pause"] = False

    def pause(self) -> None:
        """确保进入暂停态（幂等）。"""
        self._submit(self._do_pause, label="pause")

    def _do_pause(self) -> None:
        self._player["pause"] = True

    def toggle_pause(self) -> None:
        self._submit(self._do_toggle_pause, label="toggle-pause")

    def _do_toggle_pause(self) -> None:
        self._player["pause"] = not bool(self._player["pause"])

    def stop(self) -> None:
        self._submit(self._do_stop, label="stop", heavy=True)

    def _do_stop(self) -> None:
        self._player.command("stop")

    def replay(self) -> None:
        """从头重播（播完后按空格 / 点画面）。mpv 无需 stop，直接 seek 回 0。"""
        self._submit(self._do_replay, label="replay", heavy=True)

    def _do_replay(self) -> None:
        with self._state_lock:
            self._end_flag = False
            self._error_flag = False
        self._player["pause"] = True
        self._player.command("seek", 0.0, "absolute", "exact")
        self._player["pause"] = False

    # ---------------- 时间 / 进度 ----------------
    def get_time_ms(self) -> int:
        return self._snapshot().time_ms

    def get_length_ms(self) -> int:
        return self._snapshot().length_ms

    def set_time_ms(self, ms: int) -> None:
        self._submit(self._do_set_time, max(0, int(ms)), label="seek")

    def _do_set_time(self, ms: int) -> None:
        target = max(0, int(ms)) / 1000.0
        length = float(self._prop("duration", 0.0) or 0.0)
        if length > 0:
            target = min(target, length)
        self._player.command("seek", target, "absolute", "exact")

    def seek_by(self, delta_ms: int) -> None:
        """相对跳转；末尾留余量，避免一按快进就触发播完续播。"""
        self._submit(self._do_seek_by, int(delta_ms), label="seek-by")

    def _do_seek_by(self, delta_ms: int) -> None:
        current = float(self._prop("time_pos", 0.0) or 0.0)
        target = max(0.0, current + int(delta_ms) / 1000.0)
        length = float(self._prop("duration", 0.0) or 0.0)
        if length > 0:
            tail = min(0.5, max(0.0, length / 10.0))
            target = min(target, max(0.0, length - tail))
        self._player.command("seek", target, "absolute", "exact")

    # ---------------- 倍速 / 音量 ----------------
    def set_rate(self, rate: float) -> None:
        self._submit(self._do_set_rate, float(rate), label="rate")

    def _do_set_rate(self, rate: float) -> None:
        self._player["speed"] = float(rate)

    def get_rate(self) -> float:
        return self._snapshot().rate

    def set_volume(self, volume: int) -> None:
        self._submit(self._do_set_volume, int(volume), label="volume")

    def _do_set_volume(self, volume: int) -> None:
        self._player["volume"] = max(0, min(100, int(volume)))

    def get_volume(self) -> int:
        return self._snapshot().volume

    def set_mute(self, muted: bool) -> None:
        self._submit(self._do_set_mute, bool(muted), label="mute")

    def _do_set_mute(self, muted: bool) -> None:
        self._player["mute"] = bool(muted)

    def is_muted(self) -> bool:
        return self._snapshot().muted

    # ---------------- 帧 ----------------
    def next_frame(self) -> None:
        """mpv 原生 frame-step，仅在暂停态有效。"""
        self._submit(self._do_next_frame, label="next-frame")

    def _do_next_frame(self) -> None:
        self._player.command("frame-step")

    def previous_frame(self) -> None:
        """mpv 原生 frame-back-step——VLC 引擎没有的能力。"""
        self._submit(self._do_previous_frame, label="previous-frame")

    def _do_previous_frame(self) -> None:
        self._player.command("frame-back-step")

    def get_fps(self) -> float:
        return self._snapshot().fps

    # ---------------- 状态 ----------------
    def is_paused(self) -> bool:
        return self._snapshot().state == _State.Paused

    def is_playing(self) -> bool:
        return self._snapshot().state == _State.Playing

    def is_error(self) -> bool:
        try:
            return self._snapshot().state == _State.Error
        except Exception:
            return False

    def is_end_reached(self) -> bool:
        with self._state_lock:
            if self._end_flag:
                return True
            return self._cached.state == _State.Ended

    def set_end_reached_callback(self, callback) -> None:
        """注册播完回调。mpv 事件在构造时已挂好，这里只换外部转发目标。"""
        self._end_cb = callback

    # ---------------- 释放 ----------------
    def release(self) -> None:
        if self._closed:
            return
        self._submit(self._do_release, label="release", heavy=True)
        self._closed = True
        self._tasks.put(None)

    def _do_release(self) -> None:
        try:
            if self._end_hook is not None:
                self._end_hook.unregister_mpv_events()
        except Exception as exc:
            logger.debug("注销 mpv 事件失败: %s", exc)
        try:
            if self._player is not None:
                self._player.terminate()
        except Exception as exc:
            logger.warning("释放 mpv 实例异常: %s", exc)
