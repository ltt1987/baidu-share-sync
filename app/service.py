"""把登录会话、分享、同步串起来；负责串行执行、调度和失败通知。"""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import config, logs, notify, schedule as sched
from .baidu import auth as bauth
from .baidu import share as bshare
from .baidu.errors import AuthExpired, BaiduError
from .baidu.pan import Pan
from .baidu.session import Session
from .db import DB
from .sync import SyncRunner

log = logging.getLogger("service")


def validate_schedule(hours: str, interval_minutes: int, cron: str) -> None:
    sched.validate(hours, interval_minutes, cron)


class Service:
    def __init__(self, db: DB):
        self.db = db
        self.scheduler = AsyncIOScheduler(timezone=config.TZ)
        self._run_lock = asyncio.Lock()      # 所有订阅串行执行，避免并发触发风控
        self._running: set[str] = set()
        self._qr: bauth.QRLogin | None = None
        self.notifier = notify.Notifier(db)

    # ---- 生命周期 ----
    def start(self) -> None:
        n = self.db.runs_interrupted()
        if n:
            log.warning("已将 %d 条中断的运行标记为失败", n)
        self.scheduler.start()
        for sub in self.db.sub_list():
            self.schedule(sub)
        # 登录保活：定期访问一次网盘，既刷新会话 Cookie，也能在 BDUSS 失效时第一时间发现
        self.scheduler.add_job(
            self.check_login, IntervalTrigger(hours=config.LOGIN_CHECK_HOURS, timezone=config.TZ),
            id="login-check", max_instances=1, coalesce=True,
            next_run_time=datetime.now(ZoneInfo(config.TZ)) + timedelta(minutes=2),
        )

    def stop(self) -> None:
        self.scheduler.shutdown(wait=False)

    def schedule(self, sub: dict) -> None:
        job_id = f"sub:{sub['id']}"
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
        if not sub["enabled"]:
            return
        trigger = sched.build_trigger(sub.get("hours", ""), sub["interval_minutes"], sub["cron"])
        if trigger is None:
            return
        self.scheduler.add_job(
            self._scheduled, trigger, args=[sub["id"]], id=job_id,
            max_instances=1, coalesce=True, misfire_grace_time=300,
        )

    def unschedule(self, sub_id: str) -> None:
        if self.scheduler.get_job(f"sub:{sub_id}"):
            self.scheduler.remove_job(f"sub:{sub_id}")

    def next_run(self, sub_id: str) -> str | None:
        job = self.scheduler.get_job(f"sub:{sub_id}")
        return job.next_run_time.isoformat() if job and job.next_run_time else None

    def is_running(self, sub_id: str) -> bool:
        return sub_id in self._running

    # ---- 登录 ----
    def account(self) -> dict:
        acc = self.db.kv_get("account") or {}
        return {
            "logged_in": bool(acc.get("cookies")) and not acc.get("expired"),
            "expired": bool(acc.get("expired")),
            "name": acc.get("name", ""),
            "uk": acc.get("uk", 0),
        }

    async def qr_create(self) -> dict:
        if self._qr:
            await self._qr.close()
        self._qr = bauth.QRLogin()
        qr = await self._qr.create()
        return {"sign": qr.sign, "image": qr.image_base64}

    async def qr_poll(self, sign: str) -> dict:
        if not self._qr:
            return {"state": "expired"}
        res = await self._qr.poll(sign)
        if res["state"] != "success":
            return {"state": res["state"]}
        cookies = res["cookies"]
        session = Session(cookies)
        try:
            info = await bauth.fetch_user_info(session)
        finally:
            await session.close()
        self.db.kv_set("account", {"cookies": cookies, "name": info["name"], "uk": info["uk"], "expired": False})
        await self._qr.close()
        self._qr = None
        return {"state": "success", "name": info["name"]}

    def logout(self) -> None:
        self.db.kv_del("account")

    def _mark_expired(self) -> None:
        acc = self.db.kv_get("account")
        if acc:
            acc["expired"] = True
            self.db.kv_set("account", acc)

    def _session(self) -> Session:
        acc = self.db.kv_get("account") or {}
        if not acc.get("cookies"):
            raise AuthExpired("尚未登录，请先扫码登录")
        if acc.get("expired"):
            raise AuthExpired("登录已失效，请重新扫码")
        return Session(acc["cookies"])

    # ---- 执行 ----
    async def _scheduled(self, sub_id: str) -> None:
        sub = self.db.sub_get(sub_id)
        if sub and sub["enabled"]:
            await self.run_sub(sub_id, dry=False)

    async def run_sub(self, sub_id: str, dry: bool = False) -> dict:
        """执行一次同步，返回运行记录。同一订阅正在运行时直接拒绝。"""
        sub = self.db.sub_get(sub_id)
        if not sub:
            raise KeyError("订阅不存在")
        if sub_id in self._running:
            raise RuntimeError("该订阅正在运行")
        self._running.add(sub_id)
        try:
            async with self._run_lock:
                return await self._run_locked(sub, dry)
        finally:
            self._running.discard(sub_id)

    async def _run_locked(self, sub: dict, dry: bool) -> dict:
        run_id = self.db.run_start(sub["id"], dry)
        logs.run_ctx.set(run_id)
        log.info("运行开始 订阅=%s 试运行=%s", sub["name"], dry)
        counts: dict = {}
        status, message = "failed", ""
        login_lost = False
        session: Session | None = None
        try:
            session = self._session()
            await session.ensure_bdstoken()
            key, pwd = bshare.parse_share_url(sub["share_url"], sub["password"])
            ctx = await bshare.open_share(session, key, pwd)
            await bshare.list_all_files(session, ctx)
            runner = SyncRunner(self.db, Pan(session), ctx, sub, dry=dry)
            status, message = await runner.run(run_id)
            counts = runner.counts
        except AuthExpired as e:
            if session and await self._login_still_valid(session):
                message = f"百度拒绝了写操作(登录仍有效，已保留登录状态): {e}"
            else:
                first = not (self.db.kv_get("account") or {}).get("expired")
                self._mark_expired()
                message = f"登录失效: {e}"
                login_lost = first
        except BaiduError as e:
            message = str(e)
            log.error("运行失败: %s", e)
        except Exception as e:  # noqa: BLE001  兜底，保证运行记录一定收尾
            log.exception("同步异常")
            message = f"内部错误: {type(e).__name__}: {e}"
        finally:
            if session:
                if status != "failed" or "登录" not in message:
                    self._persist_cookies(session)
                await session.close()
        self.db.run_finish(run_id, status, counts, message)
        log.info("运行结束 状态=%s %s", status, message)
        logs.run_ctx.set("-")
        if not dry:
            await self._notify_run(sub, run_id, status, message, counts, login_lost=login_lost)
        return self.db.run_get(run_id)  # type: ignore[return-value]

    async def check_login(self) -> dict:
        """检测登录是否有效，并把百度刷新过的 Cookie 回写到数据库。"""
        acc = self.db.kv_get("account") or {}
        if not acc.get("cookies"):
            return {"ok": False, "reason": "未登录"}
        if self._run_lock.locked():
            return {"ok": True, "reason": "同步进行中，跳过检测"}
        session = Session(acc["cookies"])
        try:
            info = await bauth.fetch_user_info(session)
            await session.ensure_bdstoken(force=True)
            self._persist_cookies(session)
            was_expired = acc.get("expired")
            if was_expired:
                acc["expired"] = False
                self.db.kv_set("account", {**acc, "cookies": {**acc["cookies"], **session.export_cookies()}})
            log.info("登录检测通过 用户=%s", info["name"])
            return {"ok": True, "name": info["name"]}
        except AuthExpired as e:
            log.error("登录检测失败，BDUSS 已失效，需要重新扫码: %s", e)
            first = not acc.get("expired")
            self._mark_expired()
            if first:
                await self.notifier.event(notify.LOGIN, *notify.login_message(str(e)))
            return {"ok": False, "reason": str(e)}
        except BaiduError as e:
            # 网络类错误不能判定为失效，下个周期再查
            log.warning("登录检测遇到临时错误（不改变登录状态）: %s", e)
            return {"ok": True, "reason": f"检测暂时失败: {e}"}
        finally:
            await session.close()

    def _persist_cookies(self, session: Session) -> None:
        """百度会在会话中重发 STOKEN 等 Cookie；保存最新值，下次启动直接用。"""
        acc = self.db.kv_get("account")
        if not acc or acc.get("expired"):
            return
        fresh = session.export_cookies()
        merged = {**acc["cookies"], **{k: v for k, v in fresh.items() if v}}
        if merged != acc["cookies"]:
            acc["cookies"] = merged
            self.db.kv_set("account", acc)
            log.info("已保存刷新后的会话 Cookie: %s", sorted(k for k in fresh if fresh[k] != acc["cookies"].get(k)) or "无变化")

    async def _login_still_valid(self, session: Session) -> bool:
        """errno=-6 不一定是登录过期，复核一次再决定是否让用户重新扫码。"""
        try:
            await bauth.fetch_user_info(session)
            return True
        except Exception:  # noqa: BLE001
            return False

    # ---- 通知（PushPlus）----
    async def _notify_run(self, sub: dict, run_id: str, status: str, message: str,
                          counts: dict, login_lost: bool = False) -> None:
        """规则：
        - 登录失效：只通知一次“请重新登录”（后续同类失败不再重复打扰）
        - 其他失败：发错误通知，带错误信息和运行 ID
        - 成功或部分失败：只有出现新增/更新/失败时才发汇总，全部跳过则不打扰
        """
        if login_lost:
            await self.notifier.event(notify.LOGIN, *notify.login_message(message))
            return
        if status == "failed":
            if "登录" in message and "失效" in message:
                return   # 已通知过，或登录本就处于失效状态
            await self.notifier.event(notify.ERROR, *notify.error_message(sub["name"], message, run_id))
            return
        changed = counts.get("added", 0) + counts.get("overwritten", 0) + counts.get("failed", 0)
        if changed == 0:
            return
        examples: list[str] = []
        if counts.get("failed"):
            run = self.db.run_get(run_id) or {}
            examples = [f"{i['rel']}: {i['error']}" for i in run.get("items", []) if i["status"] == "failed"][:5]
        kind = notify.CHANGES if status == "success" else notify.ERROR
        await self.notifier.event(kind, *notify.changes_message(sub["name"], counts, status, examples))
