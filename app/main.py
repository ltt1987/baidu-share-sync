from __future__ import annotations

import base64
import hmac
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import authn, config, logs, paths, schedule as sched
from .baidu.errors import BaiduError
from .baidu.share import parse_share_url
from .db import DB
from .service import Service, validate_schedule
from . import notify

logs.setup()
log = logging.getLogger("main")
STATIC = Path(__file__).parent / "static"

db: DB
service: Service
auth: authn.Auth  # 在 lifespan 中创建


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_auth(request: Request) -> None:
    if not auth.valid_session(request.cookies.get(authn.SESSION_COOKIE)):
        raise HTTPException(401, "未登录")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db, service, auth
    db = DB(config.DB_PATH)
    auth = authn.Auth(db)
    service = Service(db)
    service.start()
    if auth.uses_default_password():
        if config.GENERATED_PASSWORD:
            log.warning("未设置 ADMIN_PASSWORD，本次随机密码: %s （登录后请在右上角“全局配置”里修改）", config.ADMIN_PASSWORD)
        else:
            log.info("正在使用环境变量 ADMIN_PASSWORD 作为登录密码，建议登录后在右上角“全局配置”里修改")
    yield
    service.stop()


app = FastAPI(title="baidu-share-sync", lifespan=lifespan)
# 除 /healthz 外所有接口都要认证
api = APIRouter(dependencies=[Depends(require_auth)])


@app.exception_handler(BaiduError)
async def baidu_error_handler(_: Request, exc: BaiduError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


class SubIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    share_url: str = Field(min_length=1, max_length=500)
    password: str = Field(default="", max_length=20)
    target_path: str = Field(min_length=1, max_length=500)
    hours: str = Field(default="", max_length=80)
    interval_minutes: int = Field(default=0, ge=0, le=100000)
    cron: str = Field(default="", max_length=100)
    enabled: bool = True


class SubPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    share_url: str | None = Field(default=None, min_length=1, max_length=500)
    password: str | None = Field(default=None, max_length=20)
    target_path: str | None = Field(default=None, min_length=1, max_length=500)
    hours: str | None = Field(default=None, max_length=80)
    cron: str | None = Field(default=None, max_length=100)
    interval_minutes: int | None = Field(default=None, ge=0, le=100000)
    enabled: bool | None = None


def _validate(data: dict) -> dict:
    """校验并规整订阅字段，非法时抛 400。"""
    out = dict(data)
    try:
        if out.get("target_path") is not None:
            out["target_path"] = paths.norm_remote(out["target_path"])
            if out["target_path"] == "/" or out["target_path"].startswith(config.STAGING_ROOT):
                raise ValueError("目标路径不能是网盘根目录或程序暂存目录")
        if out.get("share_url") is not None:
            parse_share_url(out["share_url"], out.get("password") or "")
        if any(k in out for k in ("hours", "interval_minutes", "cron")):
            validate_schedule(out.get("hours") or "", out.get("interval_minutes") or 0, out.get("cron") or "")
            if out.get("hours"):
                out["hours"] = sched.format_hours(sched.parse_hours(out["hours"]))
    except (ValueError, BaiduError) as e:
        raise HTTPException(400, str(e)) from e
    return out


def _sub_view(sub: dict) -> dict:
    v = {k: sub[k] for k in ("id", "name", "share_url", "target_path", "cron", "interval_minutes", "hours")}
    v["schedule_text"] = sched.describe(sub.get("hours", ""), sub["interval_minutes"], sub["cron"])
    v["enabled"] = bool(sub["enabled"])
    v["has_password"] = bool(sub["password"])
    v["running"] = service.is_running(sub["id"])
    v["next_run"] = service.next_run(sub["id"])
    runs = db.runs_list(sub["id"], 1)
    v["last_run"] = runs[0] if runs else None
    return v


# ---------- 账号 ----------
class LoginIn(BaseModel):
    password: str = Field(max_length=200)


@app.post("/auth/login")
async def auth_login(body: LoginIn, request: Request):
    key = _client_key(request)
    wait = auth.locked(key)
    if wait:
        raise HTTPException(429, f"尝试次数过多，请 {wait} 秒后再试")
    if not auth.verify_password(body.password):
        auth.record_fail(key)
        log.warning("管理界面登录失败 来源=%s", key)
        raise HTTPException(401, "密码错误")
    auth.clear_fails(key)
    token = auth.new_session()
    resp = JSONResponse({"ok": True, "default_password": auth.uses_default_password()})
    resp.set_cookie(authn.SESSION_COOKIE, token, max_age=authn.SESSION_TTL, httponly=True, samesite="strict")
    return resp


@app.post("/auth/logout")
async def auth_logout(request: Request):
    auth.end_session(request.cookies.get(authn.SESSION_COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(authn.SESSION_COOKIE)
    return resp


class PasswordIn(BaseModel):
    old_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@api.post("/api/password")
async def change_password(body: PasswordIn, request: Request):
    key = "pw:" + _client_key(request)
    wait = auth.locked(key)
    if wait:
        raise HTTPException(429, f"尝试次数过多，请 {wait} 秒后再试")
    if not auth.verify_password(body.old_password):
        auth.record_fail(key)
        raise HTTPException(400, "当前密码不正确")
    problem = authn.check_password_policy(body.new_password)
    if problem:
        raise HTTPException(400, problem)
    if body.new_password == body.old_password:
        raise HTTPException(400, "新密码不能与当前密码相同")
    auth.clear_fails(key)
    auth.set_password(body.new_password)
    log.warning("管理密码已修改，所有旧会话已失效 来源=%s", _client_key(request))
    # 当前浏览器直接签发新会话，避免改完密码把自己踢出去
    resp = JSONResponse({"ok": True})
    resp.set_cookie(authn.SESSION_COOKIE, auth.new_session(), max_age=authn.SESSION_TTL, httponly=True, samesite="strict")
    return resp


@api.get("/api/session")
async def session_info():
    return {"ok": True, "default_password": auth.uses_default_password()}


@api.get("/api/account")
async def account():
    return service.account()


@api.post("/api/login/qr")
async def login_qr():
    return await service.qr_create()


@api.get("/api/login/poll")
async def login_poll(sign: str):
    if not re.fullmatch(r"[0-9A-Za-z_-]{6,128}", sign):
        raise HTTPException(400, "sign 非法")
    return await service.qr_poll(sign)


@api.post("/api/logout")
async def logout():
    service.logout()
    return {"ok": True}


# ---------- 订阅 ----------
@api.get("/api/subscriptions")
async def list_subs():
    return [_sub_view(s) for s in db.sub_list()]


@api.post("/api/subscriptions")
async def create_sub(body: SubIn):
    data = _validate(body.model_dump())
    sub = db.sub_create(**data)
    service.schedule(sub)
    return _sub_view(sub)


@api.patch("/api/subscriptions/{sub_id}")
async def update_sub(sub_id: str, body: SubPatch):
    cur = db.sub_get(sub_id)
    if not cur:
        raise HTTPException(404, "订阅不存在")
    patch = body.model_dump(exclude_unset=True)
    merged = {**cur, **{k: v for k, v in patch.items() if v is not None}}
    checked = _validate({
        "target_path": merged["target_path"], "share_url": merged["share_url"],
        "password": merged["password"], "cron": merged["cron"], "hours": merged["hours"],
        "interval_minutes": merged["interval_minutes"],
    })
    if "target_path" in patch and patch["target_path"] is not None:
        patch["target_path"] = checked["target_path"]
    if "hours" in patch and patch["hours"] is not None:
        patch["hours"] = checked["hours"]
    sub = db.sub_update(sub_id, **patch)
    service.schedule(sub)  # type: ignore[arg-type]
    return _sub_view(sub)  # type: ignore[arg-type]


@api.delete("/api/subscriptions/{sub_id}")
async def delete_sub(sub_id: str):
    if not db.sub_get(sub_id):
        raise HTTPException(404, "订阅不存在")
    if service.is_running(sub_id):
        raise HTTPException(409, "订阅正在运行，请稍后再删除")
    service.unschedule(sub_id)
    db.sub_delete(sub_id)
    return {"ok": True}


@api.post("/api/subscriptions/{sub_id}/run")
async def run_sub(sub_id: str, dry: bool = False):
    if not db.sub_get(sub_id):
        raise HTTPException(404, "订阅不存在")
    if service.is_running(sub_id):
        raise HTTPException(409, "该订阅正在运行")
    import asyncio

    asyncio.create_task(service.run_sub(sub_id, dry=dry))
    return {"started": True}


@api.get("/api/subscriptions/{sub_id}/runs")
async def sub_runs(sub_id: str):
    return db.runs_list(sub_id, 30)


@api.get("/api/runs/{run_id}")
async def run_detail(run_id: str):
    run = db.run_get(run_id)
    if not run:
        raise HTTPException(404, "运行记录不存在")
    return run


# ---------- 日志 / 登录检测 ----------
@api.get("/api/logs")
async def get_logs(lines: int = 300):
    return {"text": logs.tail(max(10, min(lines, 2000)))}


@api.post("/api/account/check")
async def check_account():
    return await service.check_login()


# ---------- 全局配置：PushPlus ----------
class PushIn(BaseModel):
    token: str | None = Field(default=None, max_length=100)     # None 或空串表示不修改
    clear_token: bool = False
    channel: str = Field(default="wechat", max_length=20)
    option: str = Field(default="", max_length=50)
    events: dict[str, bool] = Field(default_factory=dict)


_CHANNELS = {"wechat", "webhook", "cp", "mail", "app", "extension", "qq", "clawbot"}


@api.get("/api/settings/push")
async def get_push():
    return notify.public_view(notify.load(db))


@api.put("/api/settings/push")
async def put_push(body: PushIn):
    cur = notify.load(db)
    token = cur["token"]
    if body.clear_token:
        token = ""
    elif body.token and body.token.strip():
        token = body.token.strip()
        if not re.fullmatch(r"[0-9A-Za-z_-]{8,100}", token):
            raise HTTPException(400, "token 格式不正确（应为字母数字组成）")
    if body.channel not in _CHANNELS:
        raise HTTPException(400, f"不支持的发送渠道: {body.channel}")
    # webhook / cp / mail 渠道必须有渠道编码；qq 不填则发给自己
    if body.channel in ("webhook", "cp", "mail") and not body.option.strip():
        raise HTTPException(400, f"{body.channel} 渠道需要填写渠道编码(option)")
    events = {k: bool(body.events.get(k, cur["events"].get(k, True))) for k in notify.DEFAULT_EVENTS}
    db.kv_set(notify.KV_KEY, {"token": token, "channel": body.channel, "option": body.option.strip(), "events": events})
    return notify.public_view(notify.load(db))


@api.post("/api/settings/push/test")
async def test_push():
    res = await service.notifier.send(
        "百度分享同步：测试推送", f"<p>这是一条测试消息，收到说明 PushPlus 配置正确。</p><p>时间：{notify.now_text()}</p>",
        force=True,
    )
    if not res.ok:
        raise HTTPException(400, res.message)
    return {"ok": True, "message": "已提交到 PushPlus，请到对应渠道确认是否收到"}


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


app.include_router(api)
