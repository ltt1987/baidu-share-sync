import httpx
import pytest

from app import notify
from app.db import DB


def make(db, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return notify.Notifier(db, client=client)


def configure(db, **kw):
    db.kv_set(notify.KV_KEY, {"token": "tok1234567890", "channel": "wechat", "option": "", "events": {}, **kw})


@pytest.fixture
def db():
    return DB(":memory:")


async def test_payload_matches_pushplus_spec(db):
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), __import__("json").loads(req.content)
        return httpx.Response(200, json={"code": 200, "msg": "请求成功", "data": "abc"})

    configure(db)
    r = await make(db, handler).send("标题", "<p>内容</p>")
    assert r.ok and seen["url"] == "https://www.pushplus.plus/send"
    b = seen["body"]
    assert b["token"] == "tok1234567890" and b["title"] == "标题" and b["template"] == "html"
    assert "channel" not in b and "option" not in b     # 默认微信渠道不带这两项


async def test_webhook_channel_sends_option(db):
    seen = {}
    configure(db, channel="webhook", option="myhook")

    def handler(req):
        seen.update(__import__("json").loads(req.content))
        return httpx.Response(200, json={"code": 200, "msg": "ok", "data": "x"})

    await make(db, handler).send("t", "c")
    assert seen["channel"] == "webhook" and seen["option"] == "myhook"


@pytest.mark.parametrize("code,expect", [(903, "token 无效"), (900, "已暂停推送"), (905, "实名"), (999, "bad")])
async def test_error_codes_are_explained(db, code, expect):
    configure(db)
    n = make(db, lambda r: httpx.Response(200, json={"code": code, "msg": "bad", "data": None}))
    r = await n.send("t", "c")
    assert not r.ok and r.code == code and expect in r.message


async def test_rate_limit_900_pauses_further_sends(db):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(200, json={"code": 900, "msg": "请求次数过多", "data": None})

    configure(db)
    n = make(db, handler)
    await n.send("t", "c")
    r2 = await n.send("t", "c")
    assert len(calls) == 1 and "暂停" in r2.message
    assert (await n.send("t", "c", force=True)).code == 900   # 测试按钮可强制重试
    assert len(calls) == 2


async def test_network_error_is_reported_not_raised(db):
    def handler(req):
        raise httpx.ConnectError("boom")

    configure(db)
    r = await make(db, handler).send("t", "c")
    assert not r.ok and "ConnectError" in r.message


async def test_event_respects_switches_and_missing_token(db):
    calls = []
    n = make(db, lambda r: (calls.append(1), httpx.Response(200, json={"code": 200, "data": "x"}))[1])
    assert await n.event(notify.CHANGES, "t", "c") is None          # 未配置 token
    configure(db, events={"changes": False})
    assert await n.event(notify.CHANGES, "t", "c") is None          # 开关关闭
    assert (await n.event(notify.ERROR, "t", "c")).ok               # 其他事件默认开
    assert len(calls) == 1


async def test_event_never_raises(db):
    configure(db)

    def handler(req):
        raise RuntimeError("unexpected")

    r = await make(db, handler).event(notify.ERROR, "t", "c")
    assert r is not None and not r.ok


def test_changes_message_format_and_escaping():
    title, body = notify.changes_message("我的<订阅>", {"added": 0, "overwritten": 1, "skipped": 23, "failed": 0}, "success", [])
    assert "同步任务，新增：0、更新：1、跳过：23" in body and "&lt;订阅&gt;" in body and "<订阅>" not in body
    assert "失败" not in body
    _, body2 = notify.changes_message("A", {"added": 1, "overwritten": 0, "skipped": 0, "failed": 2}, "partial", ["/x: 错误<b>"])
    assert "失败：2" in body2 and "错误&lt;b&gt;" in body2


def test_public_view_never_exposes_token():
    v = notify.public_view({"token": "abcd1234efgh5678", "channel": "wechat", "option": "", "events": {}})
    assert "abcd1234efgh5678" not in str(v) and v["token_masked"] == "abcd****5678" and v["configured"]
