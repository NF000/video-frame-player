"""时间码解析：把用户输入的 ``00:05:12.480`` 变成毫秒。

为什么需要它
------------
进度条此前按千分比映射（``PROGRESS_MAX = 1000``），释放时最多偏
``duration / 1000``：

* 10 分钟的片子 → 每格 600ms → ±0.6 秒 ≈ 15 帧（25fps）；
* 但界面同时显示精确到「帧 372」。

也就是说**显示精度比实际定位精度高一个量级**，对逐帧分析工具是会误导人的。
改法分两步：进度条本身改成毫秒刻度（见 ``ui/main_window.py``），并给出
一个「输入时间码直接跳转」的入口，让用户能把位置钉到毫秒。

支持写法
--------
====================  ================================  ==========
输入                  含义                              结果(ms)
====================  ================================  ==========
``00:05:12.480``      时:分:秒.毫秒                      312480
``05:12.480``         分:秒.毫秒                         312480
``12.48``             秒.两位小数                         12480
``123``               纯数字按**秒**解析                  123000
``480ms``             显式毫秒                            480
====================  ================================  ==========

非最后一段必须 0–59；毫秒最多三位；中文全角冒号、逗号小数都按半角处理。
只接受 ASCII 数字（``²`` 这类上标字符是 ``isdigit()`` 为真但不能 ``int()``
的陷阱），解析失败返回 ``None``（调用方负责提示格式），不抛异常。
格式化函数对 inf / nan 等异常输入按 0 显示，同样不抛异常。
"""
from __future__ import annotations

MAX_PARTS = 3


def _ascii_digits(text: str) -> bool:
    """只认 ASCII 0-9。``str.isdigit()`` 对 ``²`` 也返回 True，但 ``int('²')`` 抛 ValueError。"""
    return text.isascii() and text.isdigit()


def _safe_ms(value: object) -> int:
    """显示用毫秒收敛：非法值 / inf / nan 一律按 0，不让格式化抛异常。"""
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def parse_timecode(text: str) -> int | None:
    """解析时间码为毫秒；无法识别返回 None。"""
    raw = (text or "").strip()
    if not raw:
        return None
    # 全角冒号 / 逗号 / 句号：中文输入法下很容易打出来
    text_norm = (
        raw.replace("：", ":").replace("，", ".").replace(",", ".")
    )

    if text_norm.lower().endswith("ms"):
        body = text_norm[:-2].strip()
        if not _ascii_digits(body):
            return None
        try:
            return int(body)
        except ValueError:   # 超长数字串（Python 3.11+ 位数上限）
            return None

    parts = text_norm.split(":")
    if not 1 <= len(parts) <= MAX_PARTS:
        return None

    total_seconds = 0
    frac_ms = 0
    for index, part in enumerate(parts):
        is_last = index == len(parts) - 1
        digits, dot, frac = part.partition(".")
        if dot:
            # 只有最后一段允许小数（毫秒）
            if not is_last or not _ascii_digits(frac) or len(frac) > 3:
                return None
            frac_ms = int(frac.ljust(3, "0"))
        digits = digits or "0"
        if not _ascii_digits(digits):
            return None
        try:
            value = int(digits)
        except ValueError:   # 超长数字串
            return None
        # 除第一段外，分 / 秒都必须 0–59（"12:99" 不是合法时间码）
        if index > 0 and value > 59:
            return None
        total_seconds += value * (60 ** (len(parts) - 1 - index))

    return total_seconds * 1000 + frac_ms


def format_timecode(ms: int) -> str:
    """毫秒 -> ``HH:MM:SS.mmm``，供时间码输入框预填与提示。"""
    value = _safe_ms(ms)
    seconds, millis = divmod(value, 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def format_clock(ms: int) -> str:
    """毫秒 -> ``MM:SS`` 或 ``H:MM:SS``（状态栏 / 时间标签用，不带毫秒）。

    与 ``format_timecode`` 的区别：这个是「给人一眼看进度」的短格式，
    毫秒会频繁跳字显得噪；需要精确定位时用时间码输入框。
    """
    seconds = _safe_ms(ms) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"

