"""日志：文件滚动 + 运行 ID 关联 + 敏感信息脱敏。"""
from __future__ import annotations

import contextvars
import logging
import os
import re
from datetime import datetime
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

from . import config

run_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("run_ctx", default="-")

_SENSITIVE = ("bdstoken", "randsk", "BDCLND", "BDUSS", "STOKEN", "PTOKEN", "pwd", "password")
_PATTERN = re.compile(
    r"(?i)(%s)((?:%%22|[\"']?\s*[=:]\s*[\"']?))([^&\"'\s,;}]+)" % "|".join(_SENSITIVE)
)


def mask(value: str) -> str:
    value = str(value)
    return value[:3] + "***" if len(value) > 6 else "***"


def redact(text: str) -> str:
    """遮蔽 URL 参数、JSON 字段、Cookie 里的令牌类内容。"""
    return _PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}{mask(m.group(3))}", text)


def redact_params(params: dict | None) -> dict:
    if not params:
        return {}
    return {k: (mask(v) if k in _SENSITIVE else v) for k, v in params.items()}


class _TZFormatter(logging.Formatter):
    """日志时间用 TZ 配置的时区。

    不能依赖 time.localtime：python:slim 镜像没有系统 zoneinfo，TZ 不生效，
    日志会悄悄变成 UTC，与定时任务（走 tzdata 包）差 8 小时，排查时很误导。
    """

    def __init__(self, fmt: str, tz: str):
        super().__init__(fmt)
        try:
            self._tz = ZoneInfo(tz)
        except Exception:  # noqa: BLE001  时区名写错时退回 UTC，而不是启动失败
            self._tz = ZoneInfo("UTC")

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, self._tz).strftime("%Y-%m-%d %H:%M:%S")


class _RunFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.run = run_ctx.get()
        return True


def setup() -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    fmt = _TZFormatter("%(asctime)s %(levelname)-7s [%(run)s] %(name)s: %(message)s", config.TZ)
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    flt = _RunFilter()
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    stream.addFilter(flt)
    root.addHandler(stream)
    log_dir = config.DATA_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(log_dir / "app.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(flt)
    root.addHandler(fh)
    # httpx 自带的请求日志会把 bdstoken 等写进 URL，改由我们自己带脱敏地记录
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def tail(lines: int = 300) -> str:
    path = config.DATA_DIR / "logs" / "app.log"
    if not path.exists():
        return ""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - 512 * 1024))
        data = f.read().decode("utf-8", errors="replace")
    return "\n".join(data.splitlines()[-lines:])
