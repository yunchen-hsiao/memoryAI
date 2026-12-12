"""Detect explicit time ranges in a Chinese chat question.

"上個月我跟小明怎麼了" should retrieve last month's events chronologically instead of
relying on semantic similarity alone. Only unambiguous expressions are recognised;
vague words such as 「最近」 are deliberately ignored so casual chat is not filtered.
"""

from __future__ import annotations

import calendar
import datetime
import re
from dataclasses import dataclass

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "兩": 2, "二": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}


@dataclass(frozen=True)
class DateRange:
    start: str
    end: str
    label: str


def _cn_number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    if not text:
        return None
    if text == "十":
        return 10
    if "十" in text:
        tens, _, ones = text.partition("十")
        tens_value = _CN_DIGITS.get(tens, None) if tens else 1
        ones_value = _CN_DIGITS.get(ones, None) if ones else 0
        if tens_value is None or ones_value is None:
            return None
        return tens_value * 10 + ones_value
    if len(text) == 1:
        return _CN_DIGITS.get(text)
    return None


def _month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    last_day = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, 1), datetime.date(year, month, last_day)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _result(start: datetime.date, end: datetime.date, label: str) -> DateRange:
    return DateRange(start.isoformat(), end.isoformat(), label)


def _safe_date(year: int, month: int, day: int) -> datetime.date | None:
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


_NUM = r"([0-9]+|[零〇一二兩三四五六七八九十]+)"


def detect_date_range(text: str, today: datetime.date) -> DateRange | None:
    if not text:
        return None
    t = text.replace(" ", "")

    # Explicit full dates: 2026-08-05, 2026/8/5, 2026年8月5日
    match = re.search(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})[日號号]?", t)
    if match:
        day = _safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if day:
            return _result(day, day, day.isoformat())

    # Explicit year + month: 2026-08, 2026/8, 2026年8月
    match = re.search(r"(20\d{2})(?:[-/]|年)(\d{1,2})(?:月)?(?![\d日號号])", t)
    if match and 1 <= int(match.group(2)) <= 12:
        start, end = _month_range(int(match.group(1)), int(match.group(2)))
        return _result(start, end, f"{match.group(1)}年{int(match.group(2))}月")

    # Relative years combined with a month: 去年8月 / 今年三月
    match = re.search(r"(今年|去年|前年)" + _NUM + r"月", t)
    if match:
        offset = {"今年": 0, "去年": 1, "前年": 2}[match.group(1)]
        month = _cn_number(match.group(2))
        if month and 1 <= month <= 12:
            start, end = _month_range(today.year - offset, month)
            return _result(start, end, f"{today.year - offset}年{month}月")

    # Month + day without year: 8月5日 / 八月五號
    match = re.search(_NUM + r"月" + _NUM + r"[日號号]", t)
    if match:
        month, day_number = _cn_number(match.group(1)), _cn_number(match.group(2))
        if month and day_number:
            day = _safe_date(today.year, month, day_number)
            if day and day > today:
                day = _safe_date(today.year - 1, month, day_number)
            if day:
                return _result(day, day, day.isoformat())

    # Bare month: 8月 / 八月 (most recent occurrence)
    match = re.search(r"(?<![0-9零〇一二兩三四五六七八九十個个])" + _NUM + r"月(?!份?[0-9零〇一二兩三四五六七八九十])", t)
    if match and "個月" not in t[max(0, match.start() - 1):match.end()]:
        month = _cn_number(match.group(1))
        if month and 1 <= month <= 12:
            year = today.year if month <= today.month else today.year - 1
            start, end = _month_range(year, month)
            return _result(start, end, f"{year}年{month}月")

    # Rolling windows: 過去7天 / 最近三天 / 近兩週 / 過去3個月
    match = re.search(r"(?:過去|最近|近)" + _NUM + r"(天|日|週|周|個?禮拜|個?星期|個月)", t)
    if match:
        amount = _cn_number(match.group(1))
        unit = match.group(2)
        if amount and amount <= 400:
            if unit in ("天", "日"):
                days = amount
            elif "月" in unit:
                days = amount * 30
            else:
                days = amount * 7
            return _result(today - datetime.timedelta(days=days - 1), today, f"過去{amount}{unit}")

    if "前天" in t:
        day = today - datetime.timedelta(days=2)
        return _result(day, day, "前天")
    if "昨天" in t or "昨晚" in t:
        day = today - datetime.timedelta(days=1)
        return _result(day, day, "昨天")
    if "今天" in t or "今晚" in t:
        return _result(today, today, "今天")

    monday = today - datetime.timedelta(days=today.weekday())
    if re.search(r"上(個)?(週|周|禮拜|星期)", t):
        start = monday - datetime.timedelta(days=7)
        return _result(start, start + datetime.timedelta(days=6), "上週")
    if re.search(r"(這|本)(個)?(週|周|禮拜|星期)", t):
        return _result(monday, today, "本週")

    if re.search(r"上(個)?月", t):
        year, month = _shift_month(today.year, today.month, -1)
        start, end = _month_range(year, month)
        return _result(start, end, f"{year}年{month}月")
    if re.search(r"(這|本)(個)?月", t):
        start, _ = _month_range(today.year, today.month)
        return _result(start, today, f"{today.year}年{today.month}月")

    for word, offset in (("前年", 2), ("去年", 1), ("今年", 0)):
        if word in t:
            year = today.year - offset
            start = datetime.date(year, 1, 1)
            end = datetime.date(year, 12, 31) if offset else today
            return _result(start, end, f"{year}年")

    return None
