"""网盘侧操作：列目录、建目录、转存、移动(覆盖)、删除。"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass

from .. import paths
from ..logs import redact
from .errors import BaiduError, DuplicateName, QuotaFull
from .session import APP_ID, PAN, Session, check_errno, parse_json
from .share import ShareContext

MOBILE_UA = "netdisk;P2SP;3.0.0.8;netdisk;11.12.3;ANG-AN00;android-android;10.0;JSbridge4.4.0;jointBridge;1.1.0;"
_NOT_FOUND_ERRNO = {-9, 2, 31066, -7}
log = logging.getLogger("pan")


def _brief(data: dict, limit: int = 600) -> str:
    """错误响应的脱敏摘要，写进异常信息和日志，便于直接从界面看到百度原话。"""
    return redact(json.dumps(data, ensure_ascii=False))[:limit]


@dataclass
class RemoteEntry:
    path: str
    name: str
    is_dir: bool
    size: int
    md5: str = ""


class Pan:
    def __init__(self, session: Session):
        self.s = session

    # ---- 列目录 ----
    async def list_dir(self, d: str) -> list[RemoteEntry] | None:
        """返回目录内容；目录不存在返回 None。"""
        d = paths.norm_remote(d)
        out: list[RemoteEntry] = []
        page = 1
        while True:
            text = await self.s.request(
                "GET", f"{PAN}/rest/2.0/xpan/file",
                params={
                    "method": "list", "order": "name", "desc": "0", "showempty": "0",
                    "web": "1", "page": page, "num": 1000, "dir": d,
                    "t": int(time.time() * 1000),
                },
                ua=MOBILE_UA,
            )
            data = parse_json(text)
            errno = data.get("errno", 0)
            if errno in _NOT_FOUND_ERRNO:
                return None
            check_errno(data)
            if errno != 0:
                log.error("列目录失败 dir=%s page=%d 响应=%s", d, page, _brief(data))
                raise BaiduError(f"列目录失败 dir={d} errno={errno}: {data.get('errmsg', '')}")
            batch = data.get("list") or []
            for f in batch:
                out.append(RemoteEntry(
                    path=paths.norm_remote(f.get("path", "")),
                    name=f.get("server_filename", ""),
                    is_dir=str(f.get("isdir", 0)) == "1",
                    size=int(f.get("size") or 0),
                    md5=str(f.get("md5") or ""),
                ))
            if len(batch) < 1000:
                return out
            page += 1
            if page > 10000:
                raise BaiduError(f"列目录分页超过上限: {d}")

    async def scan_tree(self, root: str, wanted_dirs: set[str]) -> dict[str, dict[str, RemoteEntry] | None]:
        """按需列举 wanted_dirs（网盘绝对路径）。返回 目录 -> {文件名: Entry}，不存在为 None。"""
        result: dict[str, dict[str, RemoteEntry] | None] = {}
        for d in sorted(wanted_dirs):
            entries = await self.list_dir(d)
            result[d] = None if entries is None else {e.name: e for e in entries}
        return result

    # ---- 建目录 ----
    async def mkdirs(self, path: str) -> None:
        path = paths.norm_remote(path)
        if path == "/":
            return
        token = await self.s.ensure_bdstoken()
        cur = ""
        missing = False
        for seg in [x for x in path.split("/") if x]:
            cur += "/" + seg
            if not missing:
                if await self.list_dir(cur) is not None:
                    continue
                missing = True
            data = parse_json(await self.s.request(
                "POST", f"{PAN}/api/create",
                params={"a": "commit", "clienttype": "0", "app_id": APP_ID, "web": "1", "bdstoken": token},
                data={"path": cur, "isdir": "1", "block_list": "[]"},
            ))
            check_errno(data)
            errno = data.get("errno", 0)
            if errno not in (0, -8):
                log.error("创建目录失败 path=%s 响应=%s", cur, _brief(data))
                raise BaiduError(f"创建目录失败 path={cur} errno={errno}: {data.get('errmsg', '')}")

    # ---- 转存 ----
    async def transfer(self, ctx: ShareContext, fs_ids: list[int], dest_dir: str) -> None:
        """把分享内的 fs_ids 转存到 dest_dir（必须已存在）。同名冲突抛 DuplicateName。"""
        if not fs_ids:
            return
        log.info("转存 %d 个文件 -> %s fs_ids=%s", len(fs_ids), dest_dir, fs_ids[:5])
        data = parse_json(await self.s.request(
            "POST", f"{PAN}/share/transfer",
            params={
                "shareid": ctx.shareid, "from": ctx.share_uk, "bdstoken": ctx.bdstoken,
                "app_id": APP_ID, "channel": "chunlei", "clienttype": "0", "web": "1",
            },
            data={"fsidlist": "[" + ",".join(str(i) for i in fs_ids) + "]", "path": dest_dir},
            referer=ctx.referer, extra_cookies=ctx.extra_cookies,
        ))
        check_errno(data)
        errno = data.get("errno", -1)
        if errno == 0:
            tid = data.get("task_id")
            has_extra = isinstance((data.get("extra") or {}).get("list"), list)
            log.info("转存已提交 dest=%s 异步任务=%s", dest_dir, tid if _is_async_task(tid) else "无(同步完成)")
            if _is_async_task(tid) and not has_extra:
                await self._wait_share_task(ctx, str(tid))
            return
        log.error("转存被拒绝 dest=%s fs_ids=%s 响应=%s", dest_dir, fs_ids[:5], _brief(data))
        _raise_transfer_error(data, dest_dir)

    async def _wait_share_task(self, ctx: ShareContext, task_id: str) -> None:
        for attempt in range(1, 181):
            if attempt > 1:
                await asyncio.sleep(1.0 if attempt <= 6 else 3.0)
            data = parse_json(await self.s.request(
                "GET", f"{PAN}/share/taskquery",
                params={
                    "taskid": task_id, "shareid": ctx.shareid, "from": ctx.share_uk,
                    "bdstoken": ctx.bdstoken, "app_id": APP_ID, "channel": "chunlei",
                    "clienttype": "0", "web": "1",
                },
                referer=ctx.referer, extra_cookies=ctx.extra_cookies,
            ))
            check_errno(data)
            if data.get("errno", 0) != 0:
                log.error("转存任务查询失败 task=%s 响应=%s", task_id, _brief(data))
                raise BaiduError(f"转存任务查询失败 task={task_id}: {_brief(data, 300)}")
            task_errno = data.get("task_errno", 0)
            if task_errno != 0:
                log.error("转存任务失败 task=%s task_errno=%s 响应=%s", task_id, task_errno, _brief(data))
                if task_errno == -30:
                    raise DuplicateName("目标目录已存在同名文件")
                if task_errno in (-32, 12):
                    raise QuotaFull("网盘空间不足")
                raise BaiduError(f"转存任务失败 task={task_id} task_errno={task_errno}: {data.get('show_msg', '')}")
            status = data.get("status", "")
            if status == "success":
                log.info("转存任务完成 task=%s 轮询%d次", task_id, attempt)
                return
            if status == "failed":
                log.error("转存任务状态 failed task=%s 响应=%s", task_id, _brief(data))
                raise BaiduError(f"转存任务失败 task={task_id}: {data.get('show_msg', '')}")
        log.error("转存任务等待超时 task=%s", task_id)
        raise BaiduError(f"转存任务等待超时 task={task_id}（已等待约 8 分钟）")

    # ---- filemanager（移动/删除）----
    async def _filemanager(self, opera: str, items: list) -> None:
        token = await self.s.ensure_bdstoken()
        log.info("filemanager %s %d 项 首项=%s", opera, len(items), items[0] if items else None)
        data = parse_json(await self.s.request(
            "POST", f"{PAN}/api/filemanager",
            params={
                "opera": opera, "async": "2", "onnest": "fail", "bdstoken": token,
                "newVerify": "1", "clienttype": "0", "app_id": APP_ID, "web": "1",
            },
            data={"filelist": json.dumps(items, ensure_ascii=False)},
        ))
        check_errno(data)
        if data.get("errno", 0) != 0:
            log.error("filemanager %s 失败 响应=%s", opera, _brief(data))
            raise BaiduError(f"{opera} 失败 errno={data.get('errno')}: {data.get('errmsg', '')} 响应={_brief(data, 300)}")
        taskid = int(data.get("taskid") or 0)
        if taskid:
            await self._wait_fm_task(taskid, opera)

    async def _wait_fm_task(self, taskid: int, opera: str) -> None:
        for attempt in range(1, 121):
            if attempt > 1:
                await asyncio.sleep(1.0 if attempt <= 6 else 3.0)
            data = parse_json(await self.s.request(
                "GET", f"{PAN}/share/taskquery",
                params={"taskid": taskid, "clienttype": "0", "app_id": APP_ID, "web": "1"},
            ))
            check_errno(data)
            if data.get("errno", 0) != 0:
                log.error("%s 任务查询失败 taskid=%s 响应=%s", opera, taskid, _brief(data))
                raise BaiduError(f"{opera} 任务查询失败 taskid={taskid} errno={data.get('errno')}")
            status = data.get("status", "")
            if status == "success":
                log.info("%s 任务完成 taskid=%s 轮询%d次", opera, taskid, attempt)
                return
            if status == "failed":
                failed = [
                    f"{i.get('path', '')}: error_code={i.get('error_code', '')}" for i in (data.get("list") or [])
                ]
                log.error("%s 任务失败 taskid=%s 响应=%s", opera, taskid, _brief(data))
                raise BaiduError(
                    f"{opera} 任务失败 taskid={taskid}: {data.get('show_msg') or data.get('errmsg') or ''} 失败项={failed[:3]}"
                )
        log.error("%s 任务等待超时 taskid=%s", opera, taskid)
        raise BaiduError(f"{opera} 任务等待超时 taskid={taskid}")

    async def move_overwrite(self, moves: list[tuple[str, str, str]]) -> None:
        """moves: [(源路径, 目标目录, 新文件名)]，目标同名则覆盖。"""
        if not moves:
            return
        items = [
            {"path": src, "dest": dest, "newname": newname, "ondup": "overwrite"}
            for src, dest, newname in moves
        ]
        await self._filemanager("move", items)

    async def delete(self, remote_paths: list[str]) -> None:
        if remote_paths:
            await self._filemanager("delete", remote_paths)


def _is_async_task(v: object) -> bool:
    if isinstance(v, str):
        return v not in ("", "0")
    if isinstance(v, (int, float)):
        return int(v) != 0
    return False


def _raise_transfer_error(data: dict, dest_dir: str = "") -> None:
    errno = data.get("errno", -1)
    if errno == 4 and isinstance(data.get("duplicated"), (dict, list)):
        raise DuplicateName(f"目标位置已存在同名文件 dest={dest_dir}")
    if errno == 12:
        info = data.get("info") or []
        inner = info[0].get("errno") if info and isinstance(info[0], dict) else None
        if inner == -30:
            raise DuplicateName(f"目标位置已存在同名文件 dest={dest_dir}")
        if inner == -32:
            raise QuotaFull("网盘空间不足")
        limit = int(data.get("target_file_nums_limit") or 0)
        if limit and int(data.get("target_file_nums") or 0) > limit:
            raise BaiduError(f"转存文件数超过上限 {limit}（本次 {data.get('target_file_nums')}），可调小 TRANSFER_BATCH")
    if errno == 4:
        raise BaiduError(f"百度返回请求超时(errno=4) dest={dest_dir}，可重试")
    raise BaiduError(f"转存失败 dest={dest_dir} errno={errno}: {_brief(data, 300)}")
