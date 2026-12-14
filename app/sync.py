"""同步引擎。

规则：
  目标不存在                      -> 新增
  目标存在但大小不同               -> 覆盖
  大小相同，分享端签名与上次记录不同 -> 覆盖（内容更新）
  其余                            -> 跳过（已有文件不处理）

覆盖流程：先转存到暂存目录，校验后用 move+ondup=overwrite 替换，转存失败不会丢旧文件。
完成判定：转存后重新列目录核对文件存在且大小一致，否则该文件记为失败。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from . import config, paths
from .baidu.errors import AuthExpired, BaiduError, DuplicateName, QuotaFull, RiskControl
from .baidu.pan import Pan, RemoteEntry
from .baidu.share import ShareContext, ShareFile
from .db import DB

log = logging.getLogger("sync")

ADD, OVERWRITE, SKIP = "add", "overwrite", "skip"
OK, FAILED, SKIPPED, PLANNED = "ok", "failed", "skipped", "planned"


@dataclass
class Plan:
    add: list[ShareFile] = field(default_factory=list)
    overwrite: list[ShareFile] = field(default_factory=list)
    skip: list[ShareFile] = field(default_factory=list)


def target_path(root: str, rel: str) -> str:
    return paths.join_remote(root, rel)


def decide(
    files: list[ShareFile],
    root: str,
    remote: dict[str, dict[str, RemoteEntry] | None],
    states: dict[str, dict],
) -> Plan:
    """纯函数：根据网盘目录实际内容和上次记录，决定每个文件的动作。"""
    plan = Plan()
    for f in files:
        dest = target_path(root, f.rel)
        parent = dest.rsplit("/", 1)[0] or "/"
        listing = remote.get(parent)
        entry = listing.get(f.name) if listing else None
        if entry is None:
            plan.add.append(f)
        elif entry.is_dir:
            # 同名目录，无法用文件覆盖；按失败项暴露给上层
            plan.overwrite.append(f)
        elif entry.size != f.size:
            plan.overwrite.append(f)
        else:
            prev = states.get(f.rel)
            if prev and prev["sig"] and f.sig and prev["sig"] != f.sig:
                plan.overwrite.append(f)
            else:
                plan.skip.append(f)
    return plan


def group_by_parent(files: list[ShareFile]) -> dict[str, list[ShareFile]]:
    groups: dict[str, list[ShareFile]] = {}
    for f in files:
        groups.setdefault(paths.parent_rel(f.rel), []).append(f)
    return groups


def chunks(seq: list, n: int):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


class Counts(dict):
    def __init__(self) -> None:
        super().__init__(total=0, added=0, overwritten=0, skipped=0, failed=0)


Retry = Callable[[Callable[[], Awaitable]], Awaitable]


async def with_retry(fn: Callable[[], Awaitable], tries: int = 3, base: float = 2.0):
    """临时性错误退避重试；登录失效/风控/空间不足/同名冲突不重试。"""
    for i in range(tries):
        try:
            return await fn()
        except (AuthExpired, RiskControl, QuotaFull, DuplicateName):
            raise
        except BaiduError as e:
            if i == tries - 1:
                raise
            log.warning("临时错误，%.0fs 后重试(%d/%d): %s", base * (2**i), i + 1, tries, e)
            await asyncio.sleep(base * (2**i))


class SyncRunner:
    def __init__(self, db: DB, pan: Pan, ctx: ShareContext, sub: dict, dry: bool = False):
        self.db, self.pan, self.ctx, self.sub, self.dry = db, pan, ctx, sub, dry
        self.root = paths.norm_remote(sub["target_path"])
        self.counts = Counts()
        self.items: list[tuple[str, str, str, int, str]] = []
        self.fatal: str = ""   # 触发后停止整个运行（登录失效/风控/空间不足）
        self.states_out: list[tuple[str, int, str]] = []

    def _item(self, f: ShareFile, action: str, status: str, error: str = "") -> None:
        self.items.append((f.rel, action, status, f.size, error[:500]))

    async def run(self, run_id: str) -> tuple[str, str]:
        """返回 (status, message)。status: success / partial / failed"""
        files = self.ctx.files
        self.counts["total"] = len(files)
        log.info("开始同步 订阅=%s(%s) 目标=%s 分享文件=%d 试运行=%s",
                 self.sub["name"], self.sub["id"], self.root, len(files), self.dry)
        if not files:
            return "success", "分享内没有文件"

        parents = {paths.join_remote(self.root, paths.parent_rel(f.rel)) for f in files}
        parents = {p if p else "/" for p in parents}
        remote = await with_retry(lambda: self.pan.scan_tree(self.root, parents))
        plan = decide(files, self.root, remote, self.db.states_get(self.sub["id"]))
        log.info("对比完成 涉及%d个目录 新增=%d 覆盖=%d 跳过=%d", len(parents), len(plan.add), len(plan.overwrite), len(plan.skip))
        for f in plan.overwrite[:20]:
            e = (remote.get(paths.join_remote(self.root, paths.parent_rel(f.rel))) or {}).get(f.name)
            log.info("  将覆盖 %s 网盘大小=%s 分享大小=%d", f.rel, e.size if e else "?", f.size)
        self.counts["skipped"] = len(plan.skip)
        for f in plan.skip:
            self._item(f, SKIP, SKIPPED)
            # 没有记录的文件补记一次签名，之后才能检测内容变化
            self.states_out.append((f.rel, f.size, f.sig))

        if self.dry:
            for f in plan.add:
                self._item(f, ADD, PLANNED)
            for f in plan.overwrite:
                self._item(f, OVERWRITE, PLANNED)
            self.counts["added"], self.counts["overwritten"] = len(plan.add), len(plan.overwrite)
            self.db.run_items_add(run_id, self.items)
            return "success", f"试运行：将新增 {len(plan.add)}，覆盖 {len(plan.overwrite)}，跳过 {len(plan.skip)}"

        try:
            if plan.add:
                await self._do_add(plan.add)
            if plan.overwrite and not self.fatal:
                await self._do_overwrite(plan.overwrite)
        except AuthExpired as e:
            self.fatal = f"登录失效: {e}"
            log.error("运行中止：%s", self.fatal)
        except RiskControl as e:
            self.fatal = f"触发风控: {e}"
            log.error("运行中止：%s", self.fatal)
        except QuotaFull as e:
            self.fatal = f"网盘空间不足: {e}"
            log.error("运行中止：%s", self.fatal)

        # 未处理就中断的项记为失败
        done = {i[0] for i in self.items}
        if self.fatal:
            for f in plan.add:
                if f.rel not in done:
                    self._item(f, ADD, FAILED, self.fatal)
                    self.counts["failed"] += 1
            for f in plan.overwrite:
                if f.rel not in done:
                    self._item(f, OVERWRITE, FAILED, self.fatal)
                    self.counts["failed"] += 1

        self.db.run_items_add(run_id, self.items)
        if self.states_out:
            self.db.states_put(self.sub["id"], self.states_out)
        c = self.counts
        msg = f"新增 {c['added']}，覆盖 {c['overwritten']}，跳过 {c['skipped']}，失败 {c['failed']}"
        failed_items = [i for i in self.items if i[2] == FAILED]
        if failed_items:
            # 把前几条失败原因直接写进运行摘要，界面不用点开明细就能看到
            msg += "；失败示例: " + " | ".join(f"{i[0]}: {i[4]}" for i in failed_items[:3])
            for i in failed_items[:50]:
                log.error("失败 %s [%s] %s", i[0], i[1], i[4])
        log.info("同步结束 %s", msg)
        if self.fatal:
            return "failed", f"{self.fatal}；{msg}"
        return ("partial" if c["failed"] else "success"), msg

    # ---- 新增 ----
    async def _do_add(self, files: list[ShareFile]) -> None:
        for rel_parent, group in group_by_parent(files).items():
            dest_dir = paths.join_remote(self.root, rel_parent)
            await with_retry(lambda: self.pan.mkdirs(dest_dir))
            for batch in chunks(group, config.TRANSFER_BATCH):
                await self._transfer_batch(batch, dest_dir, ADD)

    async def _transfer_batch(self, batch: list[ShareFile], dest_dir: str, action: str) -> None:
        err = ""
        log.info("新增批次 %d 个文件 -> %s", len(batch), dest_dir)
        try:
            await with_retry(lambda: self.pan.transfer(self.ctx, [f.fs_id for f in batch], dest_dir))
        except DuplicateName as e:
            # 目标已有同名（例如上次转存到一半）：交给校验阶段按实际结果判定
            err = str(e)
            log.warning("转存报同名冲突，按网盘实际内容校验: %s", e)
        except (AuthExpired, RiskControl, QuotaFull):
            raise
        except BaiduError as e:
            err = str(e)
            log.error("转存失败（仍会校验网盘实际内容）dest=%s: %s", dest_dir, e)

        # 以网盘实际内容为准校验每个文件
        listing = await with_retry(lambda: self.pan.list_dir(dest_dir))
        present = {e.name: e for e in (listing or [])}
        for f in batch:
            e = present.get(f.name)
            if e is not None and not e.is_dir and e.size == f.size:
                self._item(f, action, OK)
                self.counts["added"] += 1
                self.states_out.append((f.rel, f.size, f.sig))
            else:
                reason = err or ("转存后未在网盘找到该文件" if e is None else f"转存后大小不一致({e.size}≠{f.size})")
                self._item(f, action, FAILED, reason)
                self.counts["failed"] += 1

    # ---- 覆盖 ----
    async def _do_overwrite(self, files: list[ShareFile]) -> None:
        staging = f"{config.STAGING_ROOT}/{self.sub['id']}-{int(time.time())}"
        try:
            for rel_parent, group in group_by_parent(files).items():
                stage_dir = paths.join_remote(staging, rel_parent)
                dest_dir = paths.join_remote(self.root, rel_parent)
                await with_retry(lambda: self.pan.mkdirs(stage_dir))
                await with_retry(lambda: self.pan.mkdirs(dest_dir))
                for batch in chunks(group, config.MOVE_BATCH):
                    await self._overwrite_batch(batch, stage_dir, dest_dir)
        finally:
            # 暂存目录无论成败都清理；清理失败只告警，不影响结果
            try:
                await self.pan.delete([staging])
            except BaiduError as e:
                log.warning("清理暂存目录失败 %s: %s", staging, e)

    async def _overwrite_batch(self, batch: list[ShareFile], stage_dir: str, dest_dir: str) -> None:
        err = ""
        try:
            await with_retry(lambda: self.pan.transfer(self.ctx, [f.fs_id for f in batch], stage_dir))
        except (AuthExpired, RiskControl, QuotaFull):
            raise
        except BaiduError as e:
            err = f"转存到暂存目录失败: {e}"

        staged_list = await with_retry(lambda: self.pan.list_dir(stage_dir))
        staged = {e.name: e for e in (staged_list or [])}
        ready: list[ShareFile] = []
        for f in batch:
            e = staged.get(f.name)
            if e is not None and not e.is_dir and e.size == f.size:
                ready.append(f)
            else:
                self._item(f, OVERWRITE, FAILED, err or "暂存目录中未找到转存的文件，旧文件未改动")
                self.counts["failed"] += 1

        if not ready:
            return
        merr = ""
        try:
            await with_retry(lambda: self.pan.move_overwrite(
                [(f"{stage_dir}/{f.name}", dest_dir, f.name) for f in ready]
            ))
        except (AuthExpired, RiskControl):
            raise
        except BaiduError as e:
            merr = f"覆盖移动失败: {e}"

        final_list = await with_retry(lambda: self.pan.list_dir(dest_dir))
        final = {e.name: e for e in (final_list or [])}
        for f in ready:
            e = final.get(f.name)
            if e is not None and not e.is_dir and e.size == f.size:
                self._item(f, OVERWRITE, OK)
                self.counts["overwritten"] += 1
                self.states_out.append((f.rel, f.size, f.sig))
            else:
                self._item(f, OVERWRITE, FAILED, merr or "覆盖后网盘文件大小仍与分享不一致")
                self.counts["failed"] += 1
