"""分享链接：解析、打开、校验提取码、递归列文件（仅个人版 pan.baidu.com/s/…）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

from .. import paths
from .errors import BaiduError, RiskControl
from .session import APP_ID, PAN, Session, check_errno, parse_json

PAGE = 100
VIRTUAL_ROOT = re.compile(r"^/?sharelink\d+-\d+(/|$)")


@dataclass
class ShareFile:
    fs_id: int
    rel: str            # 相对分享根的路径，以 / 开头
    size: int
    name: str
    md5: str = ""
    mtime: int = 0

    @property
    def sig(self) -> str:
        """内容签名：优先 md5，没有则退化为修改时间。"""
        return self.md5 or (f"m{self.mtime}" if self.mtime else "")


@dataclass
class ShareContext:
    short_key: str
    shareid: str
    uk: str
    share_uk: str
    bdstoken: str
    randsk: str = ""
    root_title: str = ""
    files: list[ShareFile] = field(default_factory=list)

    @property
    def referer(self) -> str:
        return f"{PAN}/s/{self.short_key}"

    @property
    def extra_cookies(self) -> dict[str, str]:
        return {"randsk": self.randsk, "BDCLND": self.randsk} if self.randsk else {}


def parse_share_url(url: str, password: str = "") -> tuple[str, str]:
    """返回 (short_key, password)。short_key 形如 1AbCd...，不支持企业版。"""
    url = url.strip()
    if "pan.baidu.com" not in url and "baidu.com/s/" not in url:
        raise BaiduError("不是百度网盘分享链接")
    if "/apaas/" in url:
        raise BaiduError("暂不支持企业版分享链接")
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    pwd = (password or (qs.get("pwd") or [""])[0]).strip()
    m = re.search(r"/s/([0-9A-Za-z_-]+)", parsed.path)
    if m:
        key = m.group(1)
    elif "surl" in qs:
        key = "1" + qs["surl"][0]
    else:
        raise BaiduError("无法从链接中提取分享 ID")
    return key, pwd


async def open_share(session: Session, short_key: str, password: str) -> ShareContext:
    body = await session.request(
        "GET", f"{PAN}/s/{short_key}", referer=f"{PAN}/disk/home"
    )
    if "platform-non-found" in body or "error-404" in body:
        raise BaiduError("分享已失效或不存在")
    if '"share_page_type":"error"' in body:
        raise BaiduError("分享链接不存在或已失效")

    def grab(pattern: str) -> str:
        m = re.search(pattern, body)
        return m.group(1) if m else ""

    shareid = grab(r'"shareid"\s*:\s*"?(\d+)"?')
    # 页面里的 "uk" 是**当前查看者**的 uk（未登录时为 0，登录后是自己的 uk），不是分享者。
    # 分享者的 uk 在 share_uk 字段。校验提取码、列目录、转存都必须用 share_uk。
    share_uk = grab(r'"share_uk"\s*:\s*"?(\d+)"?')
    uk = share_uk
    bdstoken = await session.ensure_bdstoken()
    if not shareid:
        if "passport.baidu.com" in body:
            raise BaiduError("请先登录百度账号")
        if "请输入提取码" in body or "accesscode" in body:
            raise BaiduError("分享需要提取码")
        raise BaiduError("无法解析分享页面，链接可能失效")

    if not share_uk or share_uk == "0":
        raise BaiduError("无法解析分享者信息，链接可能失效")
    ctx = ShareContext(short_key, shareid, uk, share_uk, bdstoken)
    needs_pwd = "请输入提取码" in body or "accesscode" in body or "verify-form" in body
    if needs_pwd and not password:
        raise BaiduError("分享需要提取码")
    if password:
        ctx.randsk = await _verify(session, ctx, password)
    return ctx


async def _verify(session: Session, ctx: ShareContext, password: str) -> str:
    import time

    text = await session.request(
        "POST", f"{PAN}/share/verify",
        params={"shareid": ctx.shareid, "uk": ctx.uk, "t": int(time.time() * 1000), "clienttype": "1"},
        data={"pwd": password, "vcode": "", "vcode_str": "", "bdstoken": ctx.bdstoken},
        referer=f"{PAN}/s/{ctx.short_key}",
    )
    data = parse_json(text)
    errno = data.get("errno", -1)
    if errno == 0:
        randsk = data.get("randsk") or ""
        if not randsk:
            raise BaiduError("提取码验证成功但未返回 randsk")
        return randsk
    if errno == -9:
        raise BaiduError("提取码错误")
    check_errno(data)
    raise BaiduError(f"提取码验证失败 errno={errno}")


def _json_int(v: object) -> int:
    try:
        return int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


async def _list_root(session: Session, ctx: ShareContext, page: int) -> dict:
    return await session.json(
        "GET", f"{PAN}/share/list",
        params={
            "shorturl": ctx.short_key[1:] if ctx.short_key.startswith("1") else ctx.short_key,
            "root": "1", "order": "time", "desc": "1", "showempty": "0", "web": "1",
            "page": page, "num": PAGE, "view_mode": "1", "channel": "chunlei",
            "app_id": APP_ID, "bdstoken": ctx.bdstoken, "clienttype": "0",
        },
        referer=ctx.referer, extra_cookies=ctx.extra_cookies,
    )


async def _list_dir(session: Session, ctx: ShareContext, uk: str, shareid: str, d: str, page: int) -> dict:
    return await session.json(
        "GET", f"{PAN}/share/list",
        params={
            "uk": uk, "shareid": shareid, "order": "name", "desc": "0", "showempty": "0",
            "view_mode": "1", "web": "1", "page": page, "num": PAGE, "dir": d,
            "channel": "chunlei", "app_id": APP_ID, "bdstoken": ctx.bdstoken, "clienttype": "0",
        },
        referer=ctx.referer, extra_cookies=ctx.extra_cookies,
    )


def _raise_list_error(data: dict) -> None:
    errno = data.get("errno", 0)
    if errno == 0:
        return
    msgs = {-7: "分享已删除或取消", -9: "分享失效或提取码错误", -12: "访问密码错误"}
    raise BaiduError(f"获取分享列表失败 errno={errno}: {msgs.get(errno, data.get('errmsg', ''))}")


async def list_all_files(session: Session, ctx: ShareContext) -> list[ShareFile]:
    """递归列出分享内全部文件，并填充 ctx.files。"""
    entries: list[dict] = []
    page = 1
    root_uk, root_shareid = ctx.uk, ctx.shareid
    while True:
        data = await _list_root(session, ctx, page)
        _raise_list_error(data)
        if page == 1:
            ctx.root_title = data.get("title") or ""
            root_uk = str(data.get("uk") or root_uk)
            root_shareid = str(data.get("share_id") or root_shareid)
        batch = data.get("list") or []
        entries.extend(batch)
        if len(batch) < PAGE:
            break
        page += 1

    files: list[dict] = []
    queue = [e for e in entries]
    seen_dirs: set[str] = set()
    while queue:
        e = queue.pop(0)
        if str(e.get("isdir", 0)) == "1":
            d = e.get("path") or ""
            if not d or d in seen_dirs:
                continue
            seen_dirs.add(d)
            p = 1
            while True:
                data = await _list_dir(session, ctx, root_uk, root_shareid, d, p)
                _raise_list_error(data)
                batch = data.get("list") or []
                queue.extend(batch)
                if len(batch) < PAGE:
                    break
                p += 1
        else:
            files.append(e)

    ctx.files = build_files(files, ctx.root_title)
    return ctx.files


def strip_prefix(raw_path: str, root_title: str) -> str:
    """把分享内的原始路径转成相对分享根的路径。

    规则与 Rust 项目 derive_share_root 一致：
    - 带虚拟根 /sharelink<uk>-<shareid>/ 时直接剥掉虚拟根；
    - 否则剥掉 title 的父目录（保留分享根目录本身）；
    - 都判不出来时取所有文件的最长公共父目录（由 build_files 处理）。
    """
    p = "/" + raw_path.strip("/")
    if VIRTUAL_ROOT.match(p):
        parts = p.strip("/").split("/", 1)
        return "/" + (parts[1] if len(parts) > 1 else "")
    if root_title:
        title = "/" + root_title.strip("/")
        parent = title.rsplit("/", 1)[0]
        if parent and (p == parent or p.startswith(parent + "/")):
            return "/" + p[len(parent):].lstrip("/")
    return p


def build_files(raw: list[dict], root_title: str) -> list[ShareFile]:
    out: list[ShareFile] = []
    seen: set[str] = set()
    for e in raw:
        raw_path = e.get("path") or ""
        name = e.get("server_filename") or raw_path.rsplit("/", 1)[-1]
        rel = paths.safe_rel(strip_prefix(raw_path, root_title))
        if rel is None:
            raise BaiduError(f"分享内存在不安全的路径: {raw_path}")
        if rel in seen:
            continue
        seen.add(rel)
        out.append(ShareFile(
            fs_id=_json_int(e.get("fs_id") or e.get("fsid")),
            rel=rel, size=_json_int(e.get("size")), name=name,
            md5=str(e.get("md5") or ""), mtime=_json_int(e.get("server_mtime")),
        ))
    return out
