import pytest
from fastapi.testclient import TestClient



@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    from app.main import app
    with TestClient(app) as c:
        assert c.post("/auth/login", json={"password": "pw"}).status_code == 200
        yield c


def test_requires_auth(client):
    anon = TestClient(client.app)
    assert anon.get("/api/account").status_code == 401


def test_index_served(client):
    assert "百度网盘分享同步" in client.get("/").text


def test_subscription_crud_and_validation(client):
    ok = {"name": "a", "share_url": "https://pan.baidu.com/s/1AbC?pwd=abcd", "password": "",
          "target_path": "/资源/a/", "hours": "20, 8", "interval_minutes": 0}
    r = client.post("/api/subscriptions", json=ok)
    assert r.status_code == 200, r.text
    sub = r.json()
    assert sub["target_path"] == "/资源/a" and sub["next_run"]
    assert sub["hours"] == "8,20" and sub["schedule_text"] == "每天 08:00、20:00"

    assert client.post("/api/subscriptions", json={**ok, "target_path": "/"}).status_code == 400
    assert client.post("/api/subscriptions", json={**ok, "target_path": "/x/../y"}).status_code == 400
    assert client.post("/api/subscriptions", json={**ok, "hours": "25"}).status_code == 400
    assert client.post("/api/subscriptions", json={**ok, "hours": "", "interval_minutes": 2}).status_code == 400
    extra = client.post("/api/subscriptions", json={**ok, "hours": "", "interval_minutes": 90}).json()
    assert extra["schedule_text"] == "每 90 分钟"
    assert client.delete(f"/api/subscriptions/{extra['id']}").status_code == 200
    assert client.post("/api/subscriptions", json={**ok, "share_url": "https://example.com/s/1a"}).status_code == 400
    assert client.post("/api/subscriptions", json={**ok, "share_url": "https://pan.baidu.com/apaas/share?surl=a"}).status_code == 400

    r = client.patch(f"/api/subscriptions/{sub['id']}", json={"enabled": False})
    assert r.json()["enabled"] is False and r.json()["next_run"] is None
    assert client.get("/api/subscriptions").json()[0]["id"] == sub["id"]
    assert client.delete(f"/api/subscriptions/{sub['id']}").status_code == 200
    assert client.get("/api/subscriptions").json() == []


def test_run_without_login_records_failure(client):
    sub = client.post("/api/subscriptions", json={
        "name": "a", "share_url": "https://pan.baidu.com/s/1AbC", "password": "",
        "target_path": "/x", "hours": "", "interval_minutes": 0}).json()
    import time
    assert client.post(f"/api/subscriptions/{sub['id']}/run").json() == {"started": True}
    for _ in range(50):
        runs = client.get(f"/api/subscriptions/{sub['id']}/runs").json()
        if runs and runs[0]["status"] != "running":
            break
        time.sleep(0.1)
    assert runs[0]["status"] == "failed" and "登录" in runs[0]["message"]


def test_healthz_and_page_are_public_but_api_is_not(client):
    anon = TestClient(client.app)
    assert anon.get("/healthz").status_code == 200
    assert anon.get("/").status_code == 200                 # 页面本身不含数据，里面会弹出登录框
    assert anon.get("/api/subscriptions").status_code == 401


def test_logs_endpoint_and_login_check_without_login(client):
    assert "text" in client.get("/api/logs").json()
    r = client.post("/api/account/check").json()
    assert r["ok"] is False and r["reason"] == "未登录"
