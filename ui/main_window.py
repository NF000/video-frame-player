"""主窗口：控件布局、快捷键、拖拽打开、引擎接线、定时刷新。

职责边界（0.4.0 起重构）
------------------------
本文件只做「窗口该做的事」：布局、键鼠与拖拽输入、引擎后台引导与信号接线、
进度/帧号的刷新。两块重逻辑已经搬走：

* ``ui/playlist_controller.py`` —— 播放列表、切集、播完自动续播的状态机；
* ``ui/session_controller.py`` —— 观看记录的节流写盘、断点恢复与两阶段 seek。

之所以这么拆：这两块各自维护一组必须成对出现的状态（``expect_end`` /
``advancing``、``pending_seek_ms`` / ``seek_submitted``），和时序强相关，
埋在一个千行窗口类里最容易被后续改动改坏，也最难单测。

交互约定：
    空格 / 点击画面   播放 / 暂停（播完后 = 从头重播）
    方向右键        暂停态：单帧前进；播放态：快进 5 秒
    方向左键        暂停态：单帧后退；播放态：快退 5 秒
    时间码输入框    输入 00:05:12.480 回车，精确定位（绕过进度条量化）
    F / Esc         全屏 / 退出全屏

所有可交互控件设为 NoFocus，避免方向键被 QSlider / QComboBox 吞掉；
唯一例外是时间码输入框（需要键盘），它获得焦点时快捷键会让路。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from player import app_meta
from player.engine import EngineError, SUPPORTED_SUFFIXES
from player.engine_selector import select_engine as VlcEngine
from player.frames import FrameGrid
from player.playlist import PlaylistError, scan_folder

from .playlist_controller import PlaylistController
from .session_controller import SessionController
from .session_flow import RESTORE_DELAY_MS, SAVE_INTERVAL_MS
from .theme import apply as apply_theme
from .timecode import format_clock, format_timecode, parse_timecode
from .video_widget import VideoWidget

logger = logging.getLogger(__name__)

RATE_ITEMS = (("0.5x", 0.5), ("1x", 1.0), ("2x", 2.0), ("3x", 3.0))
PROGRESS_MAX = 1000   # 时长未知时的兜底刻度（毫秒刻度要等 length 出来才能用）
SEEK_STEP_MS = 5000   # 播放态方向键一次跳转 5 秒
PLAYLIST_WIDTH = 260  # 左侧播放列表固定宽度（需容纳子文件夹层级路径）
TICK_INTERVAL_MS = 200  # 状态刷新周期
UI_STALL_WARN_MS = 2000  # 两次 UI 刷新间隔超过它就在日志里留下卡顿证据

HINT = (
    "拖入视频或文件夹  ·  空格 / 点击画面 播放暂停  ·  "
    "←→ 播放 ±5s / 暂停单帧  ·  时间码回车定位  ·  F 全屏"
)


def nearest_rate_index(rate: float) -> int:
    """把存档里的倍速映射到下拉框最接近的一档。"""
    return min(range(len(RATE_ITEMS)), key=lambda i: abs(RATE_ITEMS[i][1] - rate))


class _EndBridge(QObject):
    """把引擎后台线程的事件转成 Qt 主线程信号。

    引擎回调不可重入，不能在其中操作 UI；Signal.emit() 从非 GUI 线程
    发出时，Qt 会以 queued connection 把槽函数排到主线程执行。
    """

    reached = Signal()       # 播放自然结束（引擎线程 -> 主线程）
    opened = Signal()        # 后台打开媒体完成（后台线程 -> 主线程）
    failed = Signal(str)     # 后台任务失败（后台线程 -> 主线程）


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        # 主题在 app 级设置一次；重复构造窗口（测试）时样式表相同，无副作用。
        app = QApplication.instance()
        if app is not None:
            apply_theme(app)
        self.setWindowTitle(app_meta.window_title())
        self.resize(1100, 680)
        self.setMinimumSize(760, 460)
        self.setAcceptDrops(True)

        self._engine: VlcEngine | None = None
        self._grid: FrameGrid | None = None
        self._dragging = False
        self._last_volume = 80
        self._muted = False
        self._current_path: Path | None = None
        self._error_path_reported: Path | None = None
        self._end_bridge: _EndBridge | None = None
        self._last_tick_at = 0.0    # 心跳：UI 主线程被阻塞时留日志证据

        # ---- 引擎状态 ----
        self._engine_boot_started = False
        self._engine_boot_done = False
        self._closing = False
        self._restore_timer: QTimer | None = None

        self._build_ui()
        self._bind_shortcuts()

        # 两块重逻辑的控制器；下面的宿主方法（engine/grid/open_path/...）
        # 就是它们与窗口之间的唯一接口。存档对象由 SessionController 自己
        # 构造（测试 patch ui.session_controller.SessionStore 即可注入）。
        self.playlist = PlaylistController(self._list, self)
        self.session = SessionController(self)

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._save_timer = QTimer(self)
        self._save_timer.setInterval(SAVE_INTERVAL_MS)
        self._save_timer.timeout.connect(self._save_tick)
        self._save_timer.start()

    # ---------------- 宿主接口（供 playlist / session 控制器调用） ----------------
    @property
    def engine(self) -> VlcEngine | None:
        return self._engine

    @property
    def grid(self) -> FrameGrid | None:
        return self._grid

    @property
    def current_path(self) -> Path | None:
        return self._current_path

    @property
    def closing(self) -> bool:
        """窗口是否已进入关闭流程；控制器据此放弃还挂在定时器上的活。"""
        return self._closing

    @current_path.setter
    def current_path(self, value: Path | None) -> None:
        self._current_path = value

    def rate_value(self) -> float:
        return RATE_ITEMS[self._rate_box.currentIndex()][1]

    def volume_value(self) -> int:
        return self._last_volume

    def muted_value(self) -> bool:
        return self._muted

    def open_path(self, path: str, reset_rate: bool = True) -> None:
        self.open_file(path, reset_rate=reset_rate)

    def notify(self, text: str, ms: int = 0) -> None:
        self.statusBar().showMessage(text, ms)

    def set_window_title(self, media: str = "") -> None:
        self.setWindowTitle(app_meta.window_title(media=media))

    def apply_preferences(self, state) -> None:
        """恢复倍速 / 音量 / 静音；控件信号会同步给引擎，open() 也会带上。"""
        self._rate_box.setCurrentIndex(nearest_rate_index(state.rate))
        self._volume.setValue(state.volume)
        self._mute_btn.setChecked(state.muted)

    def refresh_frame_info(self) -> None:
        if self._grid is None:
            return
        flag = " (估)" if self._grid.is_assumed_fps else ""
        self._frame_label.setText(
            f"帧 {self._grid.index}  |  {self._grid.fps:.3f} fps{flag}"
        )

    # ---------------- 界面 ----------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("central")
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)

        # 左列：播放列表 + 上/下一个按钮（全屏时整体隐藏）
        self._list_panel = QWidget(central)
        list_col = QVBoxLayout(self._list_panel)
        list_col.setContentsMargins(0, 0, 0, 0)
        list_col.setSpacing(4)
        list_header = QLabel("播放列表", self._list_panel)
        list_header.setToolTip("含子文件夹，按路径顺序排列")
        list_header.setProperty("label", True)
        list_col.addWidget(list_header)
        self._list = QListWidget(self._list_panel)
        self._list.setFixedWidth(PLAYLIST_WIDTH)
        self._list.setUniformItemSizes(True)  # 大列表避免逐项计算 sizeHint
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.itemDoubleClicked.connect(self._on_playlist_double_clicked)
        list_col.addWidget(self._list, 1)

        nav = QHBoxLayout()
        self._prev_btn = QPushButton("上一个")
        self._prev_btn.clicked.connect(self._on_play_previous)
        self._next_btn = QPushButton("下一个")
        self._next_btn.clicked.connect(self._on_play_next)
        for button in (self._prev_btn, self._next_btn):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            nav.addWidget(button)
        list_col.addLayout(nav)
        outer.addWidget(self._list_panel)

        # 右列：画面 + 两行控制栏
        right = QVBoxLayout()
        right.setSpacing(8)
        self._video = VideoWidget(central)
        # 点击画面切换播放/暂停（与空格键共用一个入口，busy 时自动忽略）
        self._video.clicked.connect(self._on_toggle_play)
        right.addWidget(self._video, 1)  # stretch=1：窗口缩放时画面自适应

        # 第一行：进度条 + 时间 + 时间码输入
        line1 = QHBoxLayout()
        self._progress = QSlider(Qt.Orientation.Horizontal)
        self._progress.setRange(0, PROGRESS_MAX)
        self._progress.setValue(0)
        self._progress.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # 进度条按毫秒刻度走（拿到时长后再改 range）；拖动时只预览，松手才 seek
        self._progress.sliderPressed.connect(self._on_slider_pressed)
        self._progress.sliderReleased.connect(self._on_slider_released)
        self._progress.valueChanged.connect(self._on_slider_value_changed)
        self._time_label = QLabel("00:00 / 00:00")
        self._time_label.setMinimumWidth(128)   # 4px 网格
        self._time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._time_label.setProperty("readout", True)
        line1.addWidget(self._progress, 1)
        line1.addWidget(self._time_label)

        # 时间码输入：进度条再精确也有量化，逐帧工具需要一个「钉到毫秒」的入口
        self._time_edit = QLineEdit()
        self._time_edit.setFixedWidth(152)
        # ClickFocus：只有用户真的点进来才拿焦点。否则窗口一打开焦点就在
        # 这里，空格 / 左右键会被输入框吞掉，快捷键像失灵了一样。
        self._time_edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._time_edit.setPlaceholderText("00:05:12.480")
        self._time_edit.setToolTip(
            "输入时间码后回车跳转：00:05:12.480 / 5:12.480 / 12.48 / 480ms"
        )
        self._time_edit.returnPressed.connect(self._on_timecode_committed)
        line1.addWidget(self._time_edit)
        right.addLayout(line1)

        # 第二行：播放控制 + 帧号 + 倍速 + 音量
        line2 = QHBoxLayout()
        self._open_btn = QPushButton("打开视频")
        self._open_btn.setObjectName("primaryButton")
        self._open_btn.clicked.connect(self._on_open_clicked)
        self._folder_btn = QPushButton("打开文件夹")
        self._folder_btn.clicked.connect(self._on_open_folder_clicked)
        self._play_btn = QPushButton("播放 / 暂停")
        self._play_btn.clicked.connect(self._on_toggle_play)
        self._stop_btn = QPushButton("停止")
        self._stop_btn.clicked.connect(self._on_stop)
        for button in (
            self._open_btn, self._folder_btn, self._play_btn, self._stop_btn
        ):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            line2.addWidget(button)

        self._frame_label = QLabel("帧 0  |  -- fps")
        self._frame_label.setMinimumWidth(160)
        self._frame_label.setProperty("readout", True)
        line2.addWidget(self._frame_label)
        line2.addStretch(1)

        rate_label = QLabel("倍速")
        rate_label.setProperty("label", True)
        line2.addWidget(rate_label)
        self._rate_box = QComboBox()
        for text, _rate in RATE_ITEMS:
            self._rate_box.addItem(text)
        self._rate_box.setCurrentIndex(1)  # 默认 1x
        self._rate_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._rate_box.currentIndexChanged.connect(self._on_rate_changed)
        line2.addWidget(self._rate_box)

        line2.addSpacing(12)
        vol_label = QLabel("音量")
        vol_label.setProperty("label", True)
        line2.addWidget(vol_label)
        self._volume = QSlider(Qt.Orientation.Horizontal)
        self._volume.setRange(0, 100)
        self._volume.setValue(self._last_volume)
        self._volume.setFixedWidth(112)
        self._volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._volume.valueChanged.connect(self._on_volume_changed)
        line2.addWidget(self._volume)

        self._mute_btn = QPushButton("静音")
        self._mute_btn.setCheckable(True)
        self._mute_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._mute_btn.toggled.connect(self._on_mute_toggled)
        line2.addWidget(self._mute_btn)
        right.addLayout(line2)

        outer.addLayout(right, 1)
        self.statusBar().showMessage("正在初始化播放器…")

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Right"), self, self._on_step_forward)
        QShortcut(QKeySequence("Left"), self, self._on_step_backward)
        QShortcut(QKeySequence("F"), self, self._toggle_fullscreen)
        QShortcut(QKeySequence("Space"), self, self._on_toggle_play)
        QShortcut(QKeySequence("Escape"), self, self._exit_fullscreen)

    def _typing_in_timecode(self) -> bool:
        """时间码输入框有焦点时，键盘快捷键必须让路（否则左右键会变成 seek）。"""
        focus = QApplication.focusWidget()
        if isinstance(focus, QLineEdit):
            return True
        # offscreen / 窗口未激活时 focusWidget() 可能是 None，
        # 再问一次控件自己，保证「正在编辑」这件事不会漏判
        return self._time_edit.hasFocus()

    # ---------------- 引擎 ----------------
    def init_engine(self, *, background: bool = True) -> None:
        """在窗口 show() 之后调用：此时视频 widget 的原生句柄才有效。

        迁移到 libmpv 后引擎构造只需几十毫秒（VLC 时代冷启动要扫 360 个
        插件 DLL，隔天首次可达 78 秒），后台引导线程与等待看门狗整块删掉。
        ``background`` 参数保留只为兼容既有 e2e 脚本，不再改变行为。
        """
        if self._engine_boot_started:
            return
        self._engine_boot_started = True
        win_id = int(self._video.win_id())   # winId() 必须在 GUI 线程取
        try:
            engine = VlcEngine(win_id)
        except Exception as exc:
            self._fail_engine_init(str(exc))
        else:
            self._finish_engine_init(engine)

    def _finish_engine_init(self, engine: VlcEngine) -> None:
        """把构造好的引擎接进 UI（同步调用，引擎回调经信号回主线程）。"""
        self._engine_boot_done = True
        if self._closing:
            logger.info("窗口已关闭，释放刚构造的引擎")
            try:
                engine.release()
            except Exception as exc:
                logger.debug("释放引擎失败: %s", exc)
            return
        try:
            self._engine = engine
            self._grid = FrameGrid(self._engine)
            self._engine.set_volume(self._last_volume)

            # 引擎后台线程的三种通知，统一转成 Qt 主线程信号
            self._end_bridge = _EndBridge()
            bridge = self._end_bridge
            bridge.reached.connect(self._on_media_end)
            bridge.opened.connect(self._on_engine_opened)
            bridge.failed.connect(self._on_engine_failed)
            self._engine.set_callbacks(
                on_opened=bridge.opened.emit,
                on_error=bridge.failed.emit,
            )

            def _on_engine_end(_event) -> None:
                # 只发信号，不碰引擎 API、不碰 UI（回调在引擎线程）
                bridge.reached.emit()

            # 引擎结束事件 + 定时轮询双保险，都汇到 try_auto_advance()
            self._engine.set_end_reached_callback(_on_engine_end)
            logger.info("播放引擎就绪: %s/lib_dir=%s", type(engine).__name__,
                        getattr(engine, "lib_dir", "n/a"))
            self.statusBar().showMessage(HINT)

            # 恢复延后：首帧已经画出来、引擎就绪之后再读记录/扫目录。
            self._restore_timer = QTimer(self)
            self._restore_timer.setSingleShot(True)
            self._restore_timer.setInterval(RESTORE_DELAY_MS)
            self._restore_timer.timeout.connect(self._restore_session)
            self._restore_timer.start()
        except Exception as exc:
            self._engine = None
            self._grid = None
            logger.exception("引擎接线异常")
            QMessageBox.critical(self, "初始化失败", f"未预期的错误: {exc}")

    def _fail_engine_init(self, message: str) -> None:
        self._engine_boot_done = True
        self._engine = None
        self._grid = None
        logger.error("播放引擎初始化失败: %s", message)
        if self._closing:
            return
        QMessageBox.critical(self, "播放器运行时错误", message)
        self.statusBar().showMessage("播放引擎不可用，请检查 vendor/mpv/ 目录")

    # ---------------- 打开单个视频 ----------------
    def _on_open_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "打开本地视频", "", "视频文件 (*.mp4 *.mkv *.avi);;所有文件 (*.*)"
        )
        if not path:
            return
        self._cancel_restore()
        self.playlist.clear()       # 打开独立文件，清掉旧列表
        self.session.set_folder("")
        self.open_file(path)

    def open_file(self, path: str, reset_rate: bool = True) -> None:
        """打开视频（异步提交给引擎后台线程，界面立即返回、不卡顿）。

        reset_rate=False 用于播放列表内部切换与断点恢复，保留当前倍速。
        真正依赖新媒体的 fps 校准放到 _on_engine_opened() 里做。
        """
        if self._engine is None or self._grid is None:
            QMessageBox.critical(
                self, "无法打开", "播放引擎未就绪，请检查 vendor/mpv/ 目录。"
            )
            return
        if not self.session.flow.restoring:
            # 用户主动打开内容：放弃尚未完成的启动恢复
            self._cancel_restore()
        try:
            if reset_rate:
                self._rate_box.setCurrentIndex(1)
            rate = RATE_ITEMS[self._rate_box.currentIndex()][1]
            # 只提交任务：打开媒体是 heavy 任务，绝不能在主线程等
            self._engine.open(
                path, rate=rate, volume=self._last_volume, muted=self._muted
            )
            self._current_path = Path(path)
            self._error_path_reported = None
            self.session.reset_position()
            self.session.mark_dirty()
            self.playlist.mark_opening()
            self._progress.setValue(0)
            self.set_window_title(media=Path(path).name)
            self.statusBar().showMessage(f"正在加载 {Path(path).name} …  |  {HINT}")
        except EngineError as exc:
            logger.error("打开视频失败: %s", exc)
            QMessageBox.critical(self, "打开失败", str(exc))
        except Exception as exc:
            logger.exception("打开视频异常")
            QMessageBox.critical(self, "打开失败", f"未预期的错误: {exc}")

    # ---------------- 打开文件夹 / 播放列表 ----------------
    def _on_open_folder_clicked(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "打开视频文件夹（自动包含所有子文件夹）", ""
        )
        if folder:
            self._cancel_restore()
            self.open_folder(folder)

    def open_folder(self, folder: str, start: int = 0, recursive: bool = True) -> None:
        """递归扫描父文件夹及其所有子文件夹，按路径顺序载入并自动播放。

        排序规则：先按子文件夹路径自然排序分组，组内再按文件名自然排序，
        因此 ``season1/ep2`` 会排在 ``season1/ep10`` 前，``season2`` 整组排最后。
        """
        errors: list[str] = []
        try:
            items = scan_folder(folder, recursive=recursive, errors=errors)
        except PlaylistError as exc:
            logger.error("扫描文件夹失败: %s", exc)
            QMessageBox.warning(self, "打开文件夹失败", str(exc))
            return
        if not items:
            scope = "该文件夹及其子文件夹" if recursive else "该文件夹"
            QMessageBox.information(
                self, "没有视频", f"{scope}里没有 mp4 / mkv / avi：\n{folder}"
            )
            return

        self.session.set_folder(folder if recursive else "")
        self.session.mark_dirty()
        self.playlist.load(items, start, root=folder)

        dir_count = len({p.parent for p in items})
        scope = "递归" if recursive else "当前层"
        skipped = f"  |  跳过 {len(errors)} 个不可读目录" if errors else ""
        self.statusBar().showMessage(
            f"已{scope}载入 {len(items)} 个视频 / {dir_count} 个目录"
            f"（按目录层级 + 文件名自然排序）: {folder}{skipped}",
            8000,
        )

    def load_files(self, files: list[Path], start: int = 0) -> None:
        """把一组拖入的视频按自然顺序组成列表并播放（用于多文件拖拽）。

        跨目录的多文件拖拽会以共同父目录为根，按相对路径排序并显示层级。
        """
        if not files:
            return
        self.session.set_folder("")   # 一组散文件不记录文件夹，避免恢复时拉进整棵树
        self.session.mark_dirty()
        self.playlist.load_files(files, start)

    def _on_play_next(self) -> None:
        self.playlist.play_next()

    def _on_play_previous(self) -> None:
        self.playlist.play_previous()

    def _on_playlist_double_clicked(self, item) -> None:
        self._cancel_restore()
        self.playlist.play_double_clicked(self._list.row(item))

    def _cancel_restore(self) -> None:
        """用户主动打开内容后，放弃尚未完成的启动恢复。"""
        self.session.cancel()

    # ---------------- 拖拽 ----------------
    def _has_video_url(self, event) -> bool:
        data = event.mimeData()
        if data is None or not data.hasUrls():
            return False
        for url in data.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_dir() or path.suffix.lower() in SUPPORTED_SUFFIXES:
                return True
        return False

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        if self._has_video_url(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        data = event.mimeData()
        if data is None or not data.hasUrls():
            event.ignore()
            return
        self._cancel_restore()
        local_paths = [Path(u.toLocalFile()) for u in data.urls() if u.isLocalFile()]

        # 拖入文件夹：直接按文件夹模式载入
        for path in local_paths:
            if path.is_dir():
                self.open_folder(str(path))
                event.acceptProposedAction()
                return

        videos = [
            p for p in local_paths
            if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
        ]
        if not videos:
            event.ignore()
            return

        if len(videos) == 1:
            # 拖单个文件：只把同层目录的视频按序组成列表，避免误把整棵目录树拉进来。
            target = videos[0]
            try:
                items = scan_folder(target.parent, recursive=False)
            except PlaylistError:
                items = [target]
            start = next(
                (
                    i for i, item in enumerate(items)
                    if item.resolve() == target.resolve()
                ),
                0,
            )
            self.session.set_folder("")
            self.playlist.load(items, start, root=target.parent)
            self.statusBar().showMessage(
                f"已载入同目录 {len(items)} 个视频；"
                "拖入父文件夹（或用「打开文件夹…」）可递归载入所有子文件夹",
                6000,
            )
        else:
            self.load_files(videos)
        event.acceptProposedAction()

    # ---------------- 播放控制 ----------------
    def _on_toggle_play(self) -> None:
        if self._typing_in_timecode():
            return   # 正在输入时间码，空格留给键盘
        # 后台正在换片时忽略播放控制，避免与 worker 线程同时操作播放引擎
        if self._engine is None or self._engine.is_busy():
            return
        try:
            if self._engine.is_end_reached():
                # 播到头之后再按空格 / 点画面 = 从头重播当前视频，
                # 以前这里是空操作（Ended 状态下 pause() 没有任何效果）。
                self._engine.replay()
                self.playlist.mark_replay()
                self.session.mark_dirty()
                self.statusBar().showMessage("从头重播", 1500)
                return
            self._engine.toggle_pause()
            self.session.mark_dirty()
        except EngineError as exc:
            self._warn(exc)

    def _on_stop(self) -> None:
        if self._engine is None:
            return
        try:
            self._engine.stop()
            self.playlist.mark_stopped()   # 手动停止不触发自动续播
            self.session.reset_position()
            self.session.mark_dirty()
            self._progress.setValue(0)
            self._time_label.setText("00:00 / 00:00")
            if self._grid is not None:
                self._grid.sync_from_time()
        except Exception as exc:
            self._warn(exc)

    def _on_rate_changed(self, index: int) -> None:
        if self._engine is None or not (0 <= index < len(RATE_ITEMS)):
            return
        try:
            self._engine.set_rate(RATE_ITEMS[index][1])
            self.session.mark_dirty()
        except EngineError as exc:
            self._warn(exc)

    def _on_volume_changed(self, value: int) -> None:
        self._last_volume = value
        self.session.mark_dirty()
        if self._engine is None:
            return
        try:
            self._engine.set_volume(value)
        except EngineError as exc:
            self._warn(exc)

    def _on_mute_toggled(self, checked: bool) -> None:
        self._muted = checked
        self._mute_btn.setText("取消静音" if checked else "静音")
        self.session.mark_dirty()
        if self._engine is None:
            return
        try:
            self._engine.set_mute(checked)
        except EngineError as exc:
            self._warn(exc)

    # ---------------- 方向键：播放态跳秒 / 暂停态步进 ----------------
    def _on_step_forward(self) -> None:
        if self._typing_in_timecode():
            return
        self._on_seek_or_step(1)

    def _on_step_backward(self) -> None:
        if self._typing_in_timecode():
            return
        self._on_seek_or_step(-1)

    def _on_seek_or_step(self, direction: int) -> None:
        """direction=+1 前进 / -1 后退。

        暂停态：调用 FrameGrid 做严格的单帧步进（原始需求）。
        播放态：按 SEEK_STEP_MS 做时间跳转，不调用 next_frame()，
                符合「播放态不触发帧步进」的约束。
        """
        if self._grid is None or self._engine is None or self._engine.is_busy():
            return
        try:
            if self._engine.is_paused():
                ok = (
                    self._grid.step_forward() if direction > 0
                    else self._grid.step_backward()
                )
                if ok:
                    self.session.mark_dirty()
                    self.refresh_frame_info()
                    self.statusBar().showMessage(
                        "单帧前进" if direction > 0 else "单帧后退", 1200
                    )
                elif direction < 0:
                    self.statusBar().showMessage("已到第一帧，无法继续后退", 1500)
                return

            if not self._engine.is_playing():
                self.statusBar().showMessage("视频未在播放，先打开视频", 1800)
                return

            self._engine.seek_by(SEEK_STEP_MS * direction)
            self._grid.sync_from_time()   # 跳转后重建帧序号，避免暂停步进错位
            self.session.mark_dirty()
            self.refresh_frame_info()
            self.statusBar().showMessage(
                f"{'快进' if direction > 0 else '快退'} "
                f"{SEEK_STEP_MS // 1000} 秒", 1500
            )
        except Exception as exc:
            self._warn(exc)

    # ---------------- 进度条 / 时间码 ----------------
    def _seek_target_ms(self) -> int:
        """进度条当前值的毫秒含义；时长未知时按兜底刻度换算。"""
        length = self._engine.get_length_ms() if self._engine is not None else 0
        value = self._progress.value()
        if length <= 0:
            return 0
        if self._progress.maximum() == length:
            return int(value)
        return int(value / PROGRESS_MAX * length)

    def _on_slider_pressed(self) -> None:
        self._dragging = True

    def _on_slider_released(self) -> None:
        self._dragging = False
        if self._engine is None or self._engine.is_busy():
            return
        try:
            length = self._engine.get_length_ms()
            if length <= 0:
                return
            target = max(0, min(self._seek_target_ms(), max(0, length - 1)))
            self._engine.set_time_ms(target)
            self.session.mark_dirty()
            if self._grid is not None:
                self._grid.sync_from_time()
            self.statusBar().showMessage(
                f"已跳转到 {format_timecode(target)}", 2000
            )
        except Exception as exc:
            self._warn(exc)

    def _on_slider_value_changed(self, value: int) -> None:
        """拖拽过程中预览目标时间，不真正 seek。"""
        if not self._dragging or self._engine is None:
            return
        length = self._engine.get_length_ms()
        if length > 0:
            preview = max(0, min(self._seek_target_ms(), length))
            self._time_label.setText(
                f"{format_clock(preview)} / {format_clock(length)}"
            )

    def _on_timecode_committed(self) -> None:
        """时间码回车：精确跳到毫秒，绕开进度条的刻度量化。"""
        text = self._time_edit.text()
        target = parse_timecode(text)
        if target is None:
            self.statusBar().showMessage(
                "时间码格式：00:05:12.480 / 5:12.480 / 12.48 / 480ms", 4000
            )
            return
        if self._engine is None or self._engine.is_busy():
            self.statusBar().showMessage("播放器忙，稍后再跳转", 2000)
            return
        try:
            length = self._engine.get_length_ms()
            if length > 0:
                target = max(0, min(target, length - 1))
            self._engine.set_time_ms(target)
            self.session.mark_dirty()
            if self._grid is not None:
                self._grid.sync_from_time()
            self._time_edit.clear()
            self.statusBar().showMessage(
                f"已跳转到 {format_timecode(target)}", 2500
            )
        except Exception as exc:
            self._warn(exc)

    # ---------------- 全屏 ----------------
    def _toggle_fullscreen(self) -> None:
        going_full = not self.isFullScreen()
        if going_full:
            self.showFullScreen()
        else:
            self.showNormal()
        self._list_panel.setVisible(not going_full)

    def _exit_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            self._list_panel.setVisible(True)

    # ---------------- 观看记录（转给 SessionController） ----------------
    def _save_tick(self) -> None:
        self.session.save_tick()

    def _restore_session(self) -> None:
        self.session.restore()

    # ---------------- 引擎后台线程通知（已转到 Qt 主线程）----------------
    def _on_engine_opened(self) -> None:
        """新视频在后台加载完成，此时才做依赖新媒体的 fps / 帧序号校准。"""
        if self._grid is not None:
            self._grid.reset()
        self.playlist.mark_media_opened()
        if self.session.on_media_opened():
            return   # 恢复流程已接管断点 seek
        self.refresh_frame_info()
        if self._current_path is not None:
            self.statusBar().showMessage(
                f"已打开 {self._current_path.name}  |  {HINT}", 3000
            )

    def _on_engine_failed(self, message: str) -> None:
        """后台任务失败：只提示状态栏，不弹模态框打断用户操作。"""
        logger.error("播放引擎后台任务失败: %s", message)
        self.session.abort()
        self.statusBar().showMessage(f"操作失败: {message}", 8000)

    # ---------------- 定时刷新 ----------------
    def _on_media_end(self) -> None:
        """引擎结束事件（已由 Qt 转到主线程），与轮询共用同一判定。"""
        try:
            self.playlist.try_auto_advance(self._engine)
        except Exception as exc:
            logger.warning("处理播放结束事件异常: %s", exc)

    def _report_playback_error(self) -> None:
        """播放引擎进入 Error 状态：写一条日志 + 状态栏提示，每个文件只报一次。"""
        path = self._current_path
        if path is None or path == self._error_path_reported:
            return
        self._error_path_reported = path
        logger.error("播放引擎进入 Error 状态（无法解码或播放失败）: %s", path)
        self.statusBar().showMessage(
            f"无法播放 {path.name}：文件可能损坏，或缺少对应解码器", 10000
        )

    def _tick(self) -> None:
        # 心跳必须在所有 early return 之前：主线程被引擎 / 消息循环卡住时，
        # 恢复后第一拍就能把停顿时长写进文件日志，即使没开 py-spy 也有证据。
        now = time.monotonic()
        if self._last_tick_at:
            gap_ms = (now - self._last_tick_at) * 1000
            if gap_ms > UI_STALL_WARN_MS:
                logger.warning(
                    "UI 主线程疑似卡顿：距上次刷新 %.0f ms"
                    "（阈值 %d ms，定时器 %d ms）",
                    gap_ms, UI_STALL_WARN_MS, TICK_INTERVAL_MS,
                )
        self._last_tick_at = now
        if self._engine is None or self._engine.is_busy():
            # 后台正在打开/停止媒体：跳过本轮全部引擎查询，避免竞态
            return
        try:
            self.playlist.try_auto_advance(self._engine)   # 播完自动切下一个
            if self._engine.is_error():
                self._report_playback_error()

            length = self._engine.get_length_ms()
            current = self._engine.get_time_ms()
            # 同步给存档：退出时不必再为「最后 200ms」额外查询引擎
            self.session.note_position(current, length)
            if not self._dragging:
                self._update_progress(current, length)
            # 刚打开视频时引擎可能还拿不到 fps，持续重试直到读到真实值
            if self._grid is not None and self._grid.is_assumed_fps:
                self._grid.refresh()
            self.refresh_frame_info()
        except Exception as exc:
            logger.debug("刷新状态失败: %s", exc)

    def _update_progress(self, current_ms: int, length_ms: int) -> None:
        """进度条按毫秒刻度：范围直接等于时长，避免千分比量化丢精度。"""
        if length_ms > 0:
            if self._progress.maximum() != length_ms:
                self._progress.setRange(0, length_ms)
            self._progress.setValue(min(max(0, current_ms), length_ms))
        elif self._progress.maximum() != PROGRESS_MAX:
            self._progress.setRange(0, PROGRESS_MAX)
        self._time_label.setText(
            f"{format_clock(current_ms)} / {format_clock(length_ms)}"
        )

    # ---------------- 通用 ----------------
    def _warn(self, exc: Exception) -> None:
        logger.warning("操作失败: %s", exc)
        self.statusBar().showMessage(f"操作失败: {exc}", 3000)

    def closeEvent(self, event) -> None:  # noqa: N802
        logger.info("=== 退出 %s v%s ===", app_meta.APP_NAME, app_meta.__version__)
        self._closing = True
        if self._restore_timer is not None:
            self._restore_timer.stop()
            self._restore_timer = None
        try:
            self._timer.stop()
            self._save_timer.stop()
            self._video.stop_click_poll()
            # 同步原子写最终快照（<1ms），不等后台队列，关窗不拖慢
            self.session.save_final()
        except Exception as exc:
            logger.warning("保存观看记录失败: %s", exc)
        try:
            if self._engine is not None:
                # release 走引擎后台线程，不会在关窗时卡住
                self._engine.release()
        except Exception as exc:
            logger.warning("退出清理异常: %s", exc)
        super().closeEvent(event)
