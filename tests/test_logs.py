from app.logs import redact, redact_params


def test_redacts_tokens_in_url_json_and_cookie():
    assert "0123456789abcdef" not in redact("GET /x?bdstoken=0123456789abcdef0123456789abcdef&dir=/a")
    assert "AbCdEfG" not in redact('{"errno":0,"randsk":"AbCdEfG%2FhIjKlMnOp"}')
    out = redact("Cookie: BDUSS=abcdefghijklmn; STOKEN=zzzzzzzzzzzzzz")
    assert "abcdefghijklmn" not in out and "zzzzzzzzzzzzzz" not in out
    assert "demo" not in redact("pwd=demo&x=1")


def test_keeps_useful_diagnostics():
    s = '{"errno":-6,"path":"/我的资源/a","request_id":123}'
    assert redact(s) == s
    assert redact("dir=/a&page=1") == "dir=/a&page=1"


def test_redact_params():
    p = redact_params({"bdstoken": "abcdefghij", "dir": "/a", "pwd": "demo"})
    assert p["dir"] == "/a" and "abcdefghij" not in p["bdstoken"] and p["pwd"] == "***"


def test_log_time_uses_configured_tz_not_system_tz():
    import logging
    from app.logs import _TZFormatter
    rec = logging.LogRecord("x", 20, "", 0, "m", (), None)
    rec.created = 1_800_000_000          # 固定时刻，UTC 为 2027-01-15 08:00:00
    assert _TZFormatter("%(asctime)s", "UTC").format(rec) == "2027-01-15 08:00:00"
    assert _TZFormatter("%(asctime)s", "Asia/Shanghai").format(rec) == "2027-01-15 16:00:00"
    assert _TZFormatter("%(asctime)s", "Not/AZone").format(rec) == "2027-01-15 08:00:00"   # 写错时区不崩溃
