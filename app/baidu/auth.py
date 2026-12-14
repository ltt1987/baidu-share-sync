"""扫码登录。流程与现有 Rust 项目 auth/qrcode.rs 一致。"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass

import httpx

from .errors import BaiduError
from .session import APP_ID, PAN, WEB_UA, Session, cookies_from_response, parse_json

PASSPORT = "https://passport.baidu.com"
TPL = "netdisk"
KEEP_COOKIES = ("BDUSS", "STOKEN", "PTOKEN", "BAIDUID", "PASSID", "BDUSS_BFESS", "STOKEN_BFESS", "SBOXTKN")


@dataclass
class QRCode:
    sign: str
    image_base64: str
    created_at: float


class QRLogin:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(timeout=20, follow_redirects=True)
        self._baiduid = ""

    async def close(self) -> None:
        await self._client.aclose()

    async def create(self) -> QRCode:
        url = (
            f"{PASSPORT}/v2/api/getqrcode?lp=pc&qrloginfrom=pc&gid=xxx&callback=tangram_guid_xxx"
            f"&apiver=v3&tt={int(time.time() * 1000)}&tpl={TPL}&_={int(time.time() * 1000)}"
        )
        resp = await self._client.get(url, headers={"User-Agent": WEB_UA})
        self._baiduid = cookies_from_response(resp).get("BAIDUID", "")
        text = resp.text
        try:
            body = json.loads(text[text.index("(") + 1 : text.rindex(")")])
            imgurl = body["imgurl"]
            sign = re.search(r"sign=([^&]+)", imgurl).group(1)  # type: ignore[union-attr]
        except (ValueError, KeyError, AttributeError) as e:
            raise BaiduError(f"获取二维码失败: {text[:200]}") from e
        if imgurl.startswith("//"):
            imgurl = "https:" + imgurl
        img = await self._client.get(
            f"{PASSPORT}/v2/api/qrcode?sign={sign}&lp=mobile&qrloginfrom=mobile&tpl={TPL}",
            headers={"User-Agent": WEB_UA},
        )
        if img.status_code != 200 or not img.content:
            raise BaiduError("下载二维码图片失败")
        b64 = base64.b64encode(img.content).decode()
        return QRCode(sign=sign, image_base64=f"data:image/png;base64,{b64}", created_at=time.time())

    async def poll(self, sign: str) -> dict:
        """返回 {state: waiting|scanned|success|expired, cookies?: {...}}"""
        url = (
            f"{PASSPORT}/channel/unicast?channel_id={sign}&tpl={TPL}&apiver=v3"
            f"&tt={int(time.time() * 1000)}"
        )
        resp = await self._client.get(url, headers={"User-Agent": WEB_UA})
        try:
            outer = parse_json(resp.text.strip().strip("();"))
        except BaiduError:
            outer = {}
        try:
            inner = json.loads(outer.get("channel_v") or "{}")
        except ValueError:
            inner = {}
        v = inner.get("v") or ""
        status = inner.get("status", 0)
        if v:
            return {"state": "success", "cookies": await self._confirm(v)}
        if status == 1:
            return {"state": "scanned"}
        if status in (-1, -2):
            return {"state": "expired"}
        if outer.get("errno") not in (None, 0) and not inner:
            return {"state": "expired"}
        return {"state": "waiting"}

    async def _confirm(self, v: str) -> dict[str, str]:
        ts = int(time.time() * 1000)
        resp = await self._client.get(
            f"{PASSPORT}/v3/login/main/qrbdusslogin",
            params={
                "v": ts, "bduss": v, "u": f"{PAN}/disk/main", "tpl": TPL,
                "qrcode": 1, "apiver": "v3", "tt": ts,
            },
            headers={"User-Agent": WEB_UA},
        )
        cookies = cookies_from_response(resp)
        for r in resp.history:
            cookies.update(cookies_from_response(r))
        if "BDUSS" not in cookies:
            raise BaiduError("登录确认失败：未获取到 BDUSS，请重新扫码")
        if "BAIDUID" not in cookies and self._baiduid:
            cookies["BAIDUID"] = self._baiduid
        return {k: v for k, v in cookies.items() if k in KEEP_COOKIES}


async def fetch_user_info(session: Session) -> dict:
    """用网盘接口确认登录有效并取用户名。"""
    data = await session.json(
        "GET", f"{PAN}/rest/2.0/membership/user/info",
        params={"method": "query", "clienttype": "0", "app_id": APP_ID, "web": "1"},
    )
    info = data.get("user_info") or {}
    return {
        "uk": info.get("uk") or info.get("user_id") or 0,
        "name": info.get("username") or info.get("baidu_name") or info.get("netdisk_name") or "未知用户",
    }
