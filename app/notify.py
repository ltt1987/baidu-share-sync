"""PushPlus 推送。文档: https://www.pushplus.plus/doc/guide/api.html

POST https://www.pushplus.plus/send  JSON: token/title/content/template
返回 code=200 只表示服务端收到请求；903=token 无效；900=账号被限制（应停止继续推送）。
"""
from __future__ import annotations

import html
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from . import config
from .db import DB

log = logging.getLogger("notify")

API = "https://www.pushplus.plus/send"
TOKEN_INVALID = 903
RATE_LIMITED = 900
KV_KEY = "pushplus"

# 事件类型
CHANGES, ERROR, LOGIN = "changes", "error", "login"
DEFAULT_EVENTS = {CHANGES: True, ERROR: True, LOGIN: True}


@dataclass
class SendResult:
    ok: bool
    code: int | None
    message: str


def load(db: DB) -> dict:
    cfg = db.kv_get(KV_KEY) or {}
    return {
        "token": cfg.get("token", ""),
        "channel": cfg.get("channel", "wechat"),
        "option": cfg.get("option", ""),
        "events": {**DEFAULT_EVENTS, **(cfg.get("events") or {})},
    }


def public_view(cfg: dict) -> dict:
    """返回给前端的配置：token 只给遮蔽后的样子，不回传明文。"""
    t = cfg["token"]
    return {
        "configured": bool(t),
        "token_masked": (t[:4] + "****" + t[-4:]) if len(t) > 8 else ("****" if t else ""),
        "channel": cfg["channel"], "option": cfg["option"], "events": cfg["events"],
    }


def now_text() -> str:
    return datetime.now(ZoneInfo(config.TZ)).strftime("%Y-%m-%d %H:%M:%S")


def _esc(s: object) -> str:
    return html.escape(str(s), quote=False)


def changes_message(sub_name: str, counts: dict, status: str, failed_examples: list[str]) -> tuple[str, str]:
    """汇总文案，例如：XX同步任务，新增：0、更新：1、跳过：23。"""
    line = f"{sub_name}同步任务，新增：{counts.get('added', 0)}、更新：{counts.get('overwritten', 0)}、跳过：{counts.get('skipped', 0)}"
    if counts.get("failed"):
        line += f"、失败：{counts['failed']}"
    title = f"{sub_name} 同步完成" if status == "success" else f"{sub_name} 同步部分失败"
    parts = [f"<p>{_esc(line)}</p>", f"<p>时间：{now_text()}</p>"]
    if failed_examples:
        parts.append("<p>失败示例：</p><ul>" + "".join(f"<li>{_esc(x)}</li>" for x in failed_examples[:5]) + "</ul>")
    return title, "".join(parts)


def error_message(sub_name: str, message: str, run_id: str = "") -> tuple[str, str]:
    title = f"{sub_name} 同步失败"
    parts = [f"<p><b>{_esc(sub_name)}</b> 同步任务执行失败</p>", f"<p>时间：{now_text()}</p>",
             f"<p>错误信息：{_esc(message)}</p>"]
    if run_id:
        parts.append(f"<p>运行 ID：{_esc(run_id)}（可在管理页面“日志”中按此 ID 排查）</p>")
    return title, "".join(parts)


def login_message(reason: str) -> tuple[str, str]:
    return "百度网盘登录已失效，请重新登录", (
        f"<p>百度网盘登录已失效，<b>定时同步将无法执行</b>。</p><p>请打开管理页面，点击右上角“扫码登录”重新授权。</p>"
        f"<p>时间：{now_text()}</p><p>原因：{_esc(reason)}</p>"
    )


class Notifier:
    def __init__(self, db: DB, client: httpx.AsyncClient | None = None):
        self.db = db
        self._client = client
        self._blocked_until = 0.0     # 账号被限流(900)后暂停推送

    async def _post(self, payload: dict) -> dict:
        if self._client is not None:
            r = await self._client.post(API, json=payload)
        else:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(API, json=payload)
        try:
            return r.json()
        except ValueError:
            return {"code": r.status_code, "msg": r.text[:200]}

    async def send(self, title: str, content: str, *, cfg: dict | None = None, force: bool = False) -> SendResult:
        cfg = cfg or load(self.db)
        if not cfg["token"]:
            return SendResult(False, None, "未配置 PushPlus token")
        if not force and time.time() < self._blocked_until:
            return SendResult(False, RATE_LIMITED, "PushPlus 账号被限制，暂停推送")
        payload: dict = {"token": cfg["token"], "title": title[:100], "content": content, "template": "html"}
        if cfg["channel"] and cfg["channel"] != "wechat":
            payload["channel"] = cfg["channel"]
            if cfg["option"]:
                payload["option"] = cfg["option"]
        try:
            data = await self._post(payload)
        except httpx.HTTPError as e:
            log.error("PushPlus 请求失败: %s: %s", type(e).__name__, e)
            return SendResult(False, None, f"网络请求失败: {type(e).__name__}: {e}")
        code, msg = data.get("code"), str(data.get("msg") or "")
        if code == 200:
            log.info("PushPlus 已提交 title=%s 流水号=%s", title, data.get("data"))
            return SendResult(True, 200, "已提交")
        log.error("PushPlus 返回错误 code=%s msg=%s title=%s", code, msg, title)
        if code == RATE_LIMITED:
            self._blocked_until = time.time() + 3600
        hint = {TOKEN_INVALID: "token 无效，请检查", RATE_LIMITED: "账号被限制，已暂停推送 1 小时",
                905: "账号未实名认证", 888: "积分不足"}.get(code)  # type: ignore[arg-type]
        return SendResult(False, code, f"{hint + '：' if hint else ''}{msg}" if (hint or msg) else f"code={code}")

    async def event(self, kind: str, title: str, content: str) -> SendResult | None:
        """按事件开关推送。未配置或该事件被关闭时返回 None。失败只记日志，不抛异常。"""
        cfg = load(self.db)
        if not cfg["token"] or not cfg["events"].get(kind, True):
            return None
        try:
            return await self.send(title, content, cfg=cfg)
        except Exception as e:  # noqa: BLE001  推送失败绝不能影响同步流程
            log.exception("推送异常: %s", e)
            return SendResult(False, None, str(e))
