"""界面主题：监视器 / 仪器面板风格的深色主题，集中在一处定义。

设计方向
--------
产品是逐帧检查视频的工具，用户长时间盯着画面。界面 chrome 必须安静，
让视频画面成为唯一的亮元素；控件像仪器面板，读数用等宽字体对齐。

* **neutral ramp**：Graphite 深色，页面 / 侧栏 / 抬升面分层，不用彩色背景；
* **accent**：冷蓝（来自"技术 / 监视器"的世界），只用在主按钮、选中项和读数；
* **字体**：界面 IBM Plex Sans（缺失回退 Segoe UI / 微软雅黑），
  帧号与时间码用等宽字体，保证数字跳动时不左右晃；
* **视频区**：不在这里设置——``VideoWidget`` 自身保持纯黑，libmpv 渲染面不受影响。

``apply(app)`` 一次设置全局字体与样式表。测试用 offscreen Qt，主题同样生效，
但不改变任何控件行为或文案断言。
"""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

# Graphite 深色 neutral ramp（tokens.md）
SURFACE_DEEP = "#0f0f10"    # 侧栏 / 状态栏：最深
SURFACE_PAGE = "#141415"    # 主背景
SURFACE_CARD = "#19191b"    # 抬升一层
SURFACE_RAISED = "#232325"  # 输入框 / 活动行 / 按钮
TEXT_PRIMARY = "#ededed"
TEXT_SECONDARY = "#a1a1a6"
TEXT_MUTED = "#85858b"
HAIRLINE = "rgba(237, 237, 237, 0.09)"

ACCENT = "#74a9d8"          # 冷蓝：选中、读数、主按钮
ACCENT_DARK = "#4d83b0"     # hover / 按下
ACCENT_TEXT = "#0f0f10"     # accent 填充上的文字（对比 ≥ 4.5:1）

FONT_UI = '"IBM Plex Sans", "Segoe UI", "Microsoft YaHei UI", sans-serif'
FONT_MONO = '"IBM Plex Mono", "JetBrains Mono", Consolas, monospace'


def apply(app: QApplication) -> None:
    """设置全局字体与样式表；可重复调用，无副作用。"""
    # 回退链写在 QSS 的 font-family 里（QFont 无跨版本稳定的 setFallbacks API）。
    font = QFont("IBM Plex Sans")
    font.setPointSize(9)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)


STYLESHEET = f"""
/* ---- 基础表面 ---- */
QMainWindow, QWidget#central {{
    background: {SURFACE_PAGE};
    color: {TEXT_PRIMARY};
}}

/* ---- 左侧播放列表：最深的仪器面板 ---- */
QListWidget {{
    background: {SURFACE_DEEP};
    border: 1px solid {HAIRLINE};
    border-radius: 8px;
    padding: 4px;
    color: {TEXT_SECONDARY};
    font-family: {FONT_UI};
    font-size: 12px;
}}
QListWidget::item {{
    padding: 6px 8px;
    border-radius: 4px;
}}
QListWidget::item:hover {{
    background: {SURFACE_RAISED};
}}
QListWidget::item:selected {{
    background: {SURFACE_RAISED};
    color: {ACCENT};
    border-left: 2px solid {ACCENT};
}}

/* ---- 通用标签：三档文字色，靠颜色建立层次 ---- */
QLabel {{
    color: {TEXT_SECONDARY};
    font-family: {FONT_UI};
    font-size: 12px;
}}
QLabel[readout="true"] {{
    color: {TEXT_PRIMARY};
    font-family: {FONT_MONO};
    font-size: 12px;
}}
QLabel[label="true"] {{
    color: {TEXT_MUTED};
}}

/* ---- 按钮：抬升面 + 细边，主按钮用 accent ---- */
QPushButton {{
    background: {SURFACE_RAISED};
    border: 1px solid {HAIRLINE};
    border-radius: 6px;
    padding: 5px 12px;
    color: {TEXT_PRIMARY};
    font-family: {FONT_UI};
    font-size: 12px;
    min-height: 18px;
}}
QPushButton:hover {{
    background: #2b2b2e;
}}
QPushButton:pressed {{
    background: {SURFACE_CARD};
}}
QPushButton:checked {{
    background: {SURFACE_RAISED};
    color: {ACCENT};
    border-color: {ACCENT};
}}
QPushButton#primaryButton {{
    background: {ACCENT};
    color: {ACCENT_TEXT};
    border: none;
    font-weight: 500;
}}
QPushButton#primaryButton:hover {{
    background: {ACCENT_DARK};
    color: {TEXT_PRIMARY};
}}

/* ---- 进度条 / 音量：安静的槽 + 单一 accent 把手 ---- */
QSlider::groove:horizontal {{
    background: {SURFACE_RAISED};
    height: 4px;
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT_DARK};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {ACCENT};
    width: 10px;
    height: 10px;
    margin: -3px 0;
    border-radius: 5px;
}}
QSlider::handle:horizontal:hover {{
    background: #9cc6e8;
}}

/* ---- 时间码输入：唯一可键入处，focus 给 accent 细边 ---- */
QLineEdit {{
    background: {SURFACE_RAISED};
    border: 1px solid {HAIRLINE};
    border-radius: 6px;
    padding: 5px 8px;
    color: {TEXT_PRIMARY};
    font-family: {FONT_MONO};
    font-size: 12px;
}}
QLineEdit:focus {{
    border-color: {ACCENT};
}}
QLineEdit::placeholder {{
    color: {TEXT_MUTED};
}}

/* ---- 倍速下拉 ---- */
QComboBox {{
    background: {SURFACE_RAISED};
    border: 1px solid {HAIRLINE};
    border-radius: 6px;
    padding: 5px 8px;
    color: {TEXT_PRIMARY};
    font-family: {FONT_MONO};
    font-size: 12px;
}}
QComboBox:hover {{
    background: #2b2b2e;
}}
QComboBox QAbstractItemView {{
    background: {SURFACE_CARD};
    color: {TEXT_PRIMARY};
    border: 1px solid {HAIRLINE};
    selection-background-color: {SURFACE_RAISED};
    selection-color: {ACCENT};
}}

/* ---- 状态栏：最深的底 + 弱文字提示 ---- */
QStatusBar {{
    background: {SURFACE_DEEP};
    color: {TEXT_MUTED};
    font-family: {FONT_UI};
    font-size: 11px;
}}
QStatusBar::item {{
    border: none;
}}
"""
