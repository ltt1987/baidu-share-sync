import pytest
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app import schedule as s


def test_parse_hours_normalizes():
    assert s.parse_hours("8, 20,8") == [8, 20]
    assert s.parse_hours("0，6，12") == [0, 6, 12]       # 中文逗号
    assert s.parse_hours("") == [] and s.parse_hours("  ") == []


@pytest.mark.parametrize("bad", ["24", "-1", "8.5", "abc", "8:30", "1,,x"])
def test_parse_hours_rejects(bad):
    with pytest.raises(ValueError):
        s.parse_hours(bad)


def test_interval_bounds():
    s.validate("", 5, "")
    s.validate("", 60 * 24 * 7, "")
    for bad in (1, 4, 60 * 24 * 7 + 1):
        with pytest.raises(ValueError):
            s.validate("", bad, "")


def test_trigger_priority_hours_then_interval_then_cron():
    assert isinstance(s.build_trigger("2,14", 30, "0 * * * *"), CronTrigger)
    assert isinstance(s.build_trigger("", 30, "0 * * * *"), IntervalTrigger)
    assert isinstance(s.build_trigger("", 0, "0 * * * *"), CronTrigger)
    assert s.build_trigger("", 0, "") is None


def test_hours_trigger_fires_on_the_hour_only():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Shanghai")
    t = s.build_trigger("2,14", 0, "")
    now = datetime(2026, 1, 1, 3, 17, 40, tzinfo=tz)
    nxt = t.get_next_fire_time(None, now)
    assert (nxt.hour, nxt.minute, nxt.second) == (14, 0, 0)
    nxt2 = t.get_next_fire_time(nxt, nxt)
    assert (nxt2.day, nxt2.hour, nxt2.minute) == (2, 2, 0)


def test_describe():
    assert s.describe("8,20", 0, "") == "每天 08:00、20:00"
    assert s.describe("", 90, "") == "每 90 分钟"
    assert s.describe("", 120, "") == "每 2 小时"
    assert s.describe("", 0, "") == "仅手动"
