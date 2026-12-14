"""调度规则。

三种方式，互斥，按下面的优先级只取一种：
  1. hours            每天在指定的整点执行，如 "2,8,14,20"
  2. interval_minutes 每隔 N 分钟执行一次
  3. cron             兼容旧数据，不在界面提供

hours 只允许 0-23 的整数；执行时刻固定为整点（分钟=0）。
"""
from __future__ import annotations

from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import config

MAX_INTERVAL_MINUTES = 7 * 24 * 60
MIN_INTERVAL_MINUTES = 5   # 过于频繁容易触发风控


def parse_hours(value: str) -> list[int]:
    """'8, 20,8' -> [8, 20]；非法抛 ValueError。"""
    text = (value or "").replace("，", ",").strip()
    if not text:
        return []
    out: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise ValueError(f"执行时间只能是 0-23 的整数: {part!r}")
        h = int(part)
        if not 0 <= h <= 23:
            raise ValueError(f"执行时间必须在 0-23 之间: {h}")
        out.add(h)
    return sorted(out)


def format_hours(hours: list[int]) -> str:
    return ",".join(str(h) for h in hours)


def validate(hours: str, interval_minutes: int, cron: str) -> None:
    if interval_minutes < 0:
        raise ValueError("间隔分钟数不能为负")
    if interval_minutes and not MIN_INTERVAL_MINUTES <= interval_minutes <= MAX_INTERVAL_MINUTES:
        raise ValueError(f"间隔分钟数需在 {MIN_INTERVAL_MINUTES} 到 {MAX_INTERVAL_MINUTES} 之间（过于频繁易触发风控）")
    parse_hours(hours)
    if cron.strip():
        CronTrigger.from_crontab(cron.strip(), timezone=config.TZ)


def build_trigger(hours: str, interval_minutes: int, cron: str) -> BaseTrigger | None:
    hs = parse_hours(hours)
    if hs:
        return CronTrigger(hour=format_hours(hs), minute=0, second=0, timezone=config.TZ)
    if interval_minutes > 0:
        return IntervalTrigger(minutes=interval_minutes, timezone=config.TZ)
    if cron.strip():
        return CronTrigger.from_crontab(cron.strip(), timezone=config.TZ)
    return None


def describe(hours: str, interval_minutes: int, cron: str) -> str:
    hs = parse_hours(hours)
    if hs:
        return "每天 " + "、".join(f"{h:02d}:00" for h in hs)
    if interval_minutes > 0:
        if interval_minutes % 60 == 0:
            return f"每 {interval_minutes // 60} 小时"
        return f"每 {interval_minutes} 分钟"
    if cron.strip():
        return f"cron: {cron.strip()}"
    return "仅手动"
