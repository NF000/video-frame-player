"""时间码解析 / 格式化的回归测试。

为什么单独测它：进度条是千分比刻度，10 分钟的片子每格 600ms ≈ 15 帧，
而界面同时显示精确到帧的序号。时间码输入是「把位置钉到毫秒」的唯一入口，
解析错了会把用户送到错误的地方，所以各种写法都要钉住。
"""
from __future__ import annotations

import unittest

from ui.timecode import format_clock, format_timecode, parse_timecode


class ParseTimecodeTests(unittest.TestCase):
    def test_hms_with_millis(self) -> None:
        self.assertEqual(parse_timecode("00:05:12.480"), 312480)

    def test_ms_with_millis(self) -> None:
        self.assertEqual(parse_timecode("05:12.480"), 312480)

    def test_seconds_with_short_fraction(self) -> None:
        # .48 按毫秒补零 -> 480ms，不能当成 48ms
        self.assertEqual(parse_timecode("12.48"), 12480)
        self.assertEqual(parse_timecode("12.4"), 12400)

    def test_bare_number_is_seconds(self) -> None:
        self.assertEqual(parse_timecode("123"), 123000)

    def test_explicit_ms_suffix(self) -> None:
        self.assertEqual(parse_timecode("480ms"), 480)
        self.assertEqual(parse_timecode("480MS"), 480)
        self.assertEqual(parse_timecode("480 ms"), 480)   # 中间有空格也认

    def test_fullwidth_colon_and_comma_fraction(self) -> None:
        # 中文输入法下很容易打出全角冒号 / 逗号小数
        self.assertEqual(parse_timecode("00：05：12，480"), 312480)

    def test_whitespace_is_tolerated(self) -> None:
        self.assertEqual(parse_timecode("  01:02.5  "), 62500)

    def test_zero(self) -> None:
        self.assertEqual(parse_timecode("00:00:00.000"), 0)
        self.assertEqual(parse_timecode("0"), 0)

    def test_invalid_inputs_return_none(self) -> None:
        for text in ("", "   ", "abc", "1:2:3:4", "12:99", "..", "-5",
                     "1.2.3", "12.1234", "00:00:00."):
            self.assertIsNone(parse_timecode(text), f"{text!r} 不该被接受")

    def test_none_input(self) -> None:
        self.assertIsNone(parse_timecode(None))  # type: ignore[arg-type]

    def test_unicode_digits_are_rejected(self) -> None:
        """'²'.isdigit() 为真但 int('²') 抛 ValueError，不能让输入崩到 UI。"""
        for text in ("²ms", "00:00:0²", "1²", "00:00:00.²²", "１２３"):
            self.assertIsNone(parse_timecode(text), f"{text!r} 不该被接受")

    def test_oversized_number_returns_none(self) -> None:
        """超长数字串（Python 3.11+ int 位数上限）同样按解析失败处理。"""
        self.assertIsNone(parse_timecode("9" * 5000))
        self.assertIsNone(parse_timecode("9" * 5000 + "ms"))


class FormatTests(unittest.TestCase):
    def test_timecode_is_fixed_width(self) -> None:
        self.assertEqual(format_timecode(312480), "00:05:12.480")
        self.assertEqual(format_timecode(0), "00:00:00.000")
        self.assertEqual(format_timecode(3723400), "01:02:03.400")

    def test_timecode_roundtrip(self) -> None:
        for ms in (0, 480, 12480, 312480, 3723400):
            self.assertEqual(parse_timecode(format_timecode(ms)), ms)

    def test_clock_drops_millis(self) -> None:
        self.assertEqual(format_clock(312480), "05:12")
        self.assertEqual(format_clock(3723400), "1:02:03")
        self.assertEqual(format_clock(-5), "00:00")

    def test_non_finite_and_invalid_values_degrade_to_zero(self) -> None:
        """int(inf) 抛 OverflowError；显示函数必须兜住，不能让状态栏崩掉。"""
        for bad in (float("inf"), float("-inf"), float("nan"), "oops", None):
            self.assertEqual(format_timecode(bad), "00:00:00.000")  # type: ignore[arg-type]
            self.assertEqual(format_clock(bad), "00:00")            # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
