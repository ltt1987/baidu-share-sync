"""服务层通知规则：什么结果发什么通知。"""
import pytest

from app import notify
from app.baidu.errors import AuthExpired, BaiduError
from app.db import DB
from app.service import Service


class Recorder:
    def __init__(self):
        self.sent = []

    async def event(self, kind, title, content):
        self.sent.append((kind, title, content))


@pytest.fixture
def svc():
    db = DB(":memory:")
    s = Service(db)
    s.notifier = Recorder()
    sub = db.sub_create(name="测试订阅", share_url="u", target_path="/x")
    return s, sub, db


async def run_notify(s, sub, status, message, counts, login_lost=False):
    run_id = s.db.run_start(sub["id"], False)
    await s._notify_run(sub, run_id, status, message, counts, login_lost=login_lost)
    return s.notifier.sent


async def test_changes_summary_is_sent_when_files_changed(svc):
    s, sub, _ = svc
    sent = await run_notify(s, sub, "success", "", {"added": 0, "overwritten": 1, "skipped": 23, "failed": 0})
    assert len(sent) == 1 and sent[0][0] == notify.CHANGES
    assert "测试订阅同步任务，新增：0、更新：1、跳过：23" in sent[0][2]


async def test_no_notification_when_nothing_changed(svc):
    s, sub, _ = svc
    assert await run_notify(s, sub, "success", "", {"added": 0, "overwritten": 0, "skipped": 24, "failed": 0}) == []


async def test_error_notification_carries_message_and_run_id(svc):
    s, sub, _ = svc
    sent = await run_notify(s, sub, "failed", "转存失败 dest=/x errno=2: 转存路径不存在", {})
    assert sent[0][0] == notify.ERROR
    assert "转存路径不存在" in sent[0][2] and "运行 ID" in sent[0][2]


async def test_partial_failure_goes_through_error_channel_with_examples(svc):
    s, sub, db = svc
    run_id = db.run_start(sub["id"], False)
    db.run_items_add(run_id, [("/a.txt", "add", "failed", 1, "转存后未在网盘找到该文件"), ("/b.txt", "add", "ok", 1, "")])
    await s._notify_run(sub, run_id, "partial", "x", {"added": 1, "failed": 1})
    kind, _, body = s.notifier.sent[0]
    assert kind == notify.ERROR and "/a.txt" in body and "转存后未在网盘找到该文件" in body and "/b.txt" not in body


async def test_login_expired_notifies_once_with_login_message(svc):
    s, sub, _ = svc
    sent = await run_notify(s, sub, "failed", "登录失效: 登录已失效 errno=-6", {}, login_lost=True)
    assert [k for k, *_ in sent] == [notify.LOGIN] and "重新登录" in sent[0][1]
    # 之后登录仍处于失效状态时的失败运行不再重复通知
    s.notifier.sent.clear()
    assert await run_notify(s, sub, "failed", "登录失效: 登录已失效 errno=-6", {}, login_lost=False) == []


async def test_check_login_notifies_only_on_first_expiry(svc, monkeypatch):
    s, sub, db = svc
    db.kv_set("account", {"cookies": {"BDUSS": "x"}, "name": "n", "uk": 1, "expired": False})

    async def boom(session):
        raise AuthExpired("失效")

    monkeypatch.setattr("app.service.bauth.fetch_user_info", boom)
    assert (await s.check_login())["ok"] is False
    assert [k for k, *_ in s.notifier.sent] == [notify.LOGIN]
    await s.check_login()
    assert len(s.notifier.sent) == 1                 # 第二次检测不重复提醒
    assert db.kv_get("account")["expired"] is True


async def test_check_login_network_error_does_not_mark_expired(svc, monkeypatch):
    s, sub, db = svc
    db.kv_set("account", {"cookies": {"BDUSS": "x"}, "name": "n", "uk": 1, "expired": False})

    async def flaky(session):
        raise BaiduError("网络请求失败")

    monkeypatch.setattr("app.service.bauth.fetch_user_info", flaky)
    r = await s.check_login()
    assert r["ok"] is True and db.kv_get("account")["expired"] is False and s.notifier.sent == []


async def test_relogin_clears_expired_so_next_expiry_notifies_again(svc, monkeypatch):
    s, sub, db = svc
    db.kv_set("account", {"cookies": {"BDUSS": "x"}, "name": "n", "uk": 1, "expired": True})

    async def ok(session):
        return {"name": "n", "uk": 1}

    async def tok(self, force=False):
        return "t"

    monkeypatch.setattr("app.service.bauth.fetch_user_info", ok)
    monkeypatch.setattr("app.baidu.session.Session.ensure_bdstoken", tok)
    assert (await s.check_login())["ok"] is True
    assert db.kv_get("account")["expired"] is False
