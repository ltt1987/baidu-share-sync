"""管理界面认证：密码哈希 + 会话 Cookie + 登录限速。

- 初始密码来自环境变量 ADMIN_PASSWORD（未设置则随机生成并打印一次）。
- 在界面修改密码后，哈希保存到数据库，之后以数据库为准，环境变量不再生效。
- 会话令牌只保存 SHA-256 摘要，改密码会使所有已有会话失效。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from . import config
from .db import DB

SESSION_COOKIE = "bss_session"
SESSION_TTL = 7 * 24 * 3600
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 128
_SCRYPT = dict(n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_hash(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, dk_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except (ValueError, TypeError):
        return False


def check_password_policy(password: str) -> str | None:
    """合法返回 None，否则返回原因。"""
    if len(password) < MIN_PASSWORD_LEN:
        return f"密码至少 {MIN_PASSWORD_LEN} 位"
    if len(password) > MAX_PASSWORD_LEN:
        return f"密码最长 {MAX_PASSWORD_LEN} 位"
    if password.strip() != password:
        return "密码首尾不能有空格"
    if len(set(password)) < 4:
        return "密码过于简单"
    return None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, db: DB):
        self.db = db
        self._fails: dict[str, list[float]] = {}

    # ---- 密码 ----
    def verify_password(self, password: str) -> bool:
        stored = self.db.kv_get("admin_password_hash")
        if stored:
            return verify_hash(password, stored)
        return hmac.compare_digest(password.encode(), config.ADMIN_PASSWORD.encode())

    def uses_default_password(self) -> bool:
        return not self.db.kv_get("admin_password_hash")

    def set_password(self, new_password: str) -> None:
        self.db.kv_set("admin_password_hash", hash_password(new_password))
        self.db.kv_set("sessions", {})      # 所有会话作废，调用方需重新签发当前会话

    # ---- 会话 ----
    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        sessions = self._live_sessions()
        sessions[_digest(token)] = int(time.time()) + SESSION_TTL
        self.db.kv_set("sessions", sessions)
        return token

    def valid_session(self, token: str | None) -> bool:
        if not token:
            return False
        exp = self._live_sessions().get(_digest(token))
        return bool(exp and exp > time.time())

    def end_session(self, token: str | None) -> None:
        if not token:
            return
        sessions = self._live_sessions()
        if sessions.pop(_digest(token), None) is not None:
            self.db.kv_set("sessions", sessions)

    def _live_sessions(self) -> dict[str, int]:
        now = time.time()
        return {k: v for k, v in (self.db.kv_get("sessions") or {}).items() if v > now}

    # ---- 登录限速：同一来源 10 分钟内最多 5 次失败 ----
    def locked(self, key: str) -> int:
        """返回还需等待的秒数，0 表示未锁定。"""
        now = time.time()
        recent = [t for t in self._fails.get(key, []) if now - t < 600]
        self._fails[key] = recent
        if len(recent) >= 5:
            return int(600 - (now - recent[0])) + 1
        return 0

    def record_fail(self, key: str) -> None:
        self._fails.setdefault(key, []).append(time.time())

    def clear_fails(self, key: str) -> None:
        self._fails.pop(key, None)
