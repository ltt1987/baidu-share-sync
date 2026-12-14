"""百度会话：持有 Cookie，带限速和统一的 JSON 请求/错误处理。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

import httpx

from .. import config
from ..logs import redact, redact_params
from .errors import AuthExpired, BaiduError, RiskControl

log = logging.getLogger("baidu")

APP_ID = "250528"
WEB_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
PAN = "https://pan.baidu.com"


def parse_json(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise BaiduError(f"响应不是合法 JSON: {redact(text[:300])}") from e
    if not isinstance(data, dict):
        raise BaiduError(f"响应格式异常: {redact(text[:300])}")
    return data


def _short(url: str) -> str:
    return url.replace("https://pan.baidu.com", "").replace("https://passport.baidu.com", "passport")


class Session:
    """cookies: name -> value。额外的 randsk/BDCLND 通过 extra_cookies 单次请求附加。"""

    def __init__(self, cookies: dict[str, str], client: httpx.AsyncClient | None = None):
        # 用带域名管理的 Cookie 容器，而不是手拼 Cookie 头：访问 /disk/home 预热时
        # 百度会给 pan.baidu.com 域重发 STOKEN/PANPSC，写操作（建目录、转存、移动、删除）
        # 必须带上这些新值，否则返回 errno=-6。只读接口不受影响，所以不容易发现。
        self.cookies = dict(cookies)
        jar = httpx.Cookies()
        for k, v in self.cookies.items():
            jar.set(k, v, domain=".baidu.com", path="/")
        self._client = client or httpx.AsyncClient(timeout=30, follow_redirects=True, cookies=jar)
        self._own_client = client is None
        self._last = 0.0
        self._lock = asyncio.Lock()
        self.bdstoken: str = ""

    async def close(self) -> None:
        if self._own_client:
            await self._client.aclose()

    def set_cookie(self, name: str, value: str) -> None:
        """写入会话 Cookie（如提取码校验得到的 randsk/BDCLND）。"""
        self._client.cookies.set(name, value, domain=".baidu.com", path="/")

    def export_cookies(self) -> dict[str, str]:
        """导出当前会话里的登录 Cookie（取域名最具体的值）。"""
        out: dict[str, str] = {}
        for c in self._client.cookies.jar:
            if c.name in self.cookies and c.value:
                out[c.name] = c.value
        return out

    async def _throttle(self) -> None:
        async with self._lock:
            wait = config.MIN_REQUEST_INTERVAL - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        data: dict | None = None,
        referer: str = PAN + "/disk/main",
        extra_cookies: dict[str, str] | None = None,
        ua: str = WEB_UA,
    ) -> str:
        await self._throttle()
        for k, v in (extra_cookies or {}).items():
            self.set_cookie(k, v)
        headers = {"User-Agent": ua, "Referer": referer}
        started = time.monotonic()
        try:
            resp = await self._client.request(method, url, params=params, data=data, headers=headers)
        except httpx.HTTPError as e:
            log.error("请求失败 %s %s params=%s 耗时=%.1fs 异常=%s: %s", method, _short(url),
                      redact_params(params), time.monotonic() - started, type(e).__name__, e)
            raise BaiduError(f"网络请求失败({method} {_short(url)}): {type(e).__name__}: {e}") from e
        elapsed = time.monotonic() - started
        text = resp.text
        # 成功的请求只留一行摘要；异常状态码/重定向到登录页时把响应体片段也记下来
        suspicious = resp.status_code >= 400 or "passport.baidu.com/v3/login" in str(resp.url)
        log.log(
            logging.WARNING if suspicious else logging.DEBUG,
            "%s %s -> HTTP %s %d字节 %.1fs%s", method, _short(url), resp.status_code, len(text), elapsed,
            f" 响应片段={redact(text[:300])!r}" if suspicious else "",
        )
        if log.isEnabledFor(logging.DEBUG):
            log.debug("  params=%s 响应=%s", redact_params(params), redact(text[:500]))
        return text

    async def json(self, method: str, url: str, **kw: Any) -> dict:
        text = await self.request(method, url, **kw)
        data = parse_json(text)
        try:
            check_errno(data)
        except BaiduError:
            log.error("百度返回错误 %s %s errno=%s 响应=%s", method, _short(url), data.get("errno"), redact(text[:500]))
            raise
        return data

    # ---- bdstoken ----
    async def ensure_bdstoken(self, force: bool = False) -> str:
        if self.bdstoken and not force:
            return self.bdstoken
        await self.request("GET", f"{PAN}/disk/home")
        text = await self.request(
            "GET", f"{PAN}/api/loginStatus",
            params={"clienttype": "0", "app_id": APP_ID, "web": "1"},
        )
        token = ""
        try:
            token = parse_json(text).get("login_info", {}).get("bdstoken", "") or ""
        except BaiduError:
            if "passport.baidu.com" in text:
                raise AuthExpired("登录已失效，请重新扫码")
        if not token:
            text = await self.request(
                "GET", f"{PAN}/api/gettemplatevariable",
                params={"clienttype": "0", "app_id": APP_ID, "web": "1", "fields": '["bdstoken"]'},
            )
            data = parse_json(text)
            if data.get("errno") in (-6, 110, 111):
                raise AuthExpired("登录已失效，请重新扫码")
            token = (data.get("result") or {}).get("bdstoken", "") or ""
        if not token:
            raise AuthExpired("无法获取 bdstoken，登录可能已失效")
        self.bdstoken = token
        return token


def check_errno(data: dict) -> None:
    """通用 errno 检查：登录失效 / 风控转为专用异常，其他交给调用方。"""
    errno = data.get("errno", 0)
    if errno in (-6, 111, 31045):
        raise AuthExpired(f"登录已失效 errno={errno}，请重新扫码")
    if errno in (132, 8001, -19, -62):
        raise RiskControl(f"触发百度风控/验证 errno={errno}，请稍后再试或在网页端完成验证")


_COOKIE_RE = re.compile(r"^([^=;\s]+)=([^;]*)")


def cookies_from_response(resp: httpx.Response) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in resp.headers.get_list("set-cookie"):
        m = _COOKIE_RE.match(raw.strip())
        if m and m.group(2):
            out[m.group(1)] = m.group(2)
    return out
