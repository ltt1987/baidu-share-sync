import pytest
from fastapi.testclient import TestClient

from app import authn
from app.db import DB


def test_hash_roundtrip_and_salting():
    h1, h2 = authn.hash_password("Correct-Horse-9"), authn.hash_password("Correct-Horse-9")
    assert h1 != h2 and "Correct-Horse-9" not in h1
    assert authn.verify_hash("Correct-Horse-9", h1) and not authn.verify_hash("wrong", h1)
    assert not authn.verify_hash("x", "garbage") and not authn.verify_hash("x", "md5$aa$bb")


@pytest.mark.parametrize("pw,ok", [("abc12345!", True), ("short1", False), ("aaaaaaaaaa", False), (" leading-space1", False), ("x" * 200, False)])
def test_password_policy(pw, ok):
    assert (authn.check_password_policy(pw) is None) == ok


def test_session_lifecycle_and_password_change_revokes():
    db = DB(":memory:")
    a = authn.Auth(db)
    t = a.new_session()
    assert a.valid_session(t) and not a.valid_session("nope") and not a.valid_session(None)
    assert t not in str(db.kv_get("sessions"))       # 只存摘要
    a.set_password("Another-pass-1")
    assert not a.valid_session(t) and a.verify_password("Another-pass-1") and not a.uses_default_password()


def test_login_lockout():
    a = authn.Auth(DB(":memory:"))
    for _ in range(5):
        assert a.locked("ip") == 0
        a.record_fail("ip")
    assert a.locked("ip") > 0
    a.clear_fails("ip")
    assert a.locked("ip") == 0


@pytest.fixture
def raw(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "initial-pw-1")
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_login_flow_and_cookie_flags(raw):
    assert raw.get("/api/account").status_code == 401
    assert raw.post("/auth/login", json={"password": "bad"}).status_code == 401
    r = raw.post("/auth/login", json={"password": "initial-pw-1"})
    assert r.status_code == 200 and r.json()["default_password"] is True
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc
    assert raw.get("/api/account").status_code == 200
    raw.post("/auth/logout")
    assert raw.get("/api/account").status_code == 401


def test_brute_force_is_locked(raw):
    for _ in range(5):
        assert raw.post("/auth/login", json={"password": "bad"}).status_code == 401
    assert raw.post("/auth/login", json={"password": "bad"}).status_code == 429
    assert raw.post("/auth/login", json={"password": "initial-pw-1"}).status_code == 429   # 锁定期内正确密码也不行


def test_change_password_end_to_end(raw):
    raw.post("/auth/login", json={"password": "initial-pw-1"})
    other = TestClient(raw.app)
    other.__enter__
    other.cookies.set(authn.SESSION_COOKIE, raw.cookies.get(authn.SESSION_COOKIE))
    assert other.get("/api/account").status_code == 200

    for body, msg in [
        ({"old_password": "wrong", "new_password": "New-secret-77"}, "当前密码不正确"),
        ({"old_password": "initial-pw-1", "new_password": "short"}, "至少"),
        ({"old_password": "initial-pw-1", "new_password": "initial-pw-1"}, "不能与当前密码相同"),
    ]:
        r = raw.post("/api/password", json=body)
        assert r.status_code == 400 and msg in r.json()["detail"]

    assert raw.post("/api/password", json={"old_password": "initial-pw-1", "new_password": "New-secret-77"}).status_code == 200
    assert raw.get("/api/account").status_code == 200            # 当前浏览器被续签，不会被踢出
    assert other.get("/api/account").status_code == 401           # 其他旧会话失效
    fresh = TestClient(raw.app)
    assert fresh.post("/auth/login", json={"password": "initial-pw-1"}).status_code == 401   # 旧密码作废
    assert fresh.post("/auth/login", json={"password": "New-secret-77"}).status_code == 200
    assert raw.get("/api/session").json()["default_password"] is False


def test_push_settings_api_validation_and_masking(raw):
    raw.post("/auth/login", json={"password": "initial-pw-1"})
    assert raw.get("/api/settings/push").json()["configured"] is False
    assert raw.put("/api/settings/push", json={"token": "bad token!!", "channel": "wechat"}).status_code == 400
    assert raw.put("/api/settings/push", json={"token": "abcd1234efgh5678", "channel": "webhook"}).status_code == 400  # 缺 option
    assert raw.put("/api/settings/push", json={"token": "abcd1234efgh5678", "channel": "sms"}).status_code == 400
    r = raw.put("/api/settings/push", json={"token": "abcd1234efgh5678", "channel": "webhook", "option": "hk",
                                            "events": {"changes": False}})
    v = r.json()
    assert v["configured"] and v["events"] == {"changes": False, "error": True, "login": True}
    assert "abcd1234efgh5678" not in r.text
    # 不传 token = 保持原值
    assert raw.put("/api/settings/push", json={"channel": "webhook", "option": "hk"}).json()["configured"]
    assert raw.put("/api/settings/push", json={"clear_token": True, "channel": "wechat"}).json()["configured"] is False
    assert raw.post("/api/settings/push/test").status_code == 400
