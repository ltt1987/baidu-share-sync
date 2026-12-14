"""SQLite 存储。单连接 + 锁，数据量很小，足够用。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS subscription (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  share_url TEXT NOT NULL,
  password TEXT NOT NULL DEFAULT '',
  target_path TEXT NOT NULL,
  cron TEXT NOT NULL DEFAULT '',
  interval_minutes INTEGER NOT NULL DEFAULT 0,
  hours TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS file_state (
  sub_id TEXT NOT NULL,
  rel TEXT NOT NULL,
  size INTEGER NOT NULL,
  sig TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (sub_id, rel)
);
CREATE TABLE IF NOT EXISTS run (
  id TEXT PRIMARY KEY,
  sub_id TEXT NOT NULL,
  dry INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  started_at INTEGER NOT NULL,
  finished_at INTEGER,
  total INTEGER NOT NULL DEFAULT 0,
  added INTEGER NOT NULL DEFAULT 0,
  overwritten INTEGER NOT NULL DEFAULT 0,
  skipped INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  message TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_run_sub ON run (sub_id, started_at DESC);
CREATE TABLE IF NOT EXISTS run_item (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  rel TEXT NOT NULL,
  action TEXT NOT NULL,
  status TEXT NOT NULL,
  size INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_item_run ON run_item (run_id);
"""

KEEP_RUNS_PER_SUB = 50


class DB:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """旧库升级：补 hours 列；原来的 cron 订阅保持不变，继续生效。"""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(subscription)")}
        if "hours" not in cols:
            self._conn.execute("ALTER TABLE subscription ADD COLUMN hours TEXT NOT NULL DEFAULT ''")

    # ---- 基础 ----
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, args)
            self._conn.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ---- kv / 账号 ----
    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self._one("SELECT v FROM kv WHERE k=?", (key,))
        return json.loads(row["v"]) if row else default

    def kv_set(self, key: str, value: Any) -> None:
        self._exec(
            "INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def kv_del(self, key: str) -> None:
        self._exec("DELETE FROM kv WHERE k=?", (key,))

    # ---- 订阅 ----
    def sub_list(self) -> list[dict]:
        return self._all("SELECT * FROM subscription ORDER BY created_at")

    def sub_get(self, sub_id: str) -> dict | None:
        return self._one("SELECT * FROM subscription WHERE id=?", (sub_id,))

    def sub_create(self, **f: Any) -> dict:
        sub_id = uuid.uuid4().hex[:12]
        self._exec(
            "INSERT INTO subscription(id,name,share_url,password,target_path,cron,"
            "interval_minutes,hours,enabled,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                sub_id, f["name"], f["share_url"], f.get("password", ""), f["target_path"],
                f.get("cron", ""), int(f.get("interval_minutes", 0)), f.get("hours", ""),
                1 if f.get("enabled", True) else 0, int(time.time()),
            ),
        )
        return self.sub_get(sub_id)  # type: ignore[return-value]

    def sub_update(self, sub_id: str, **f: Any) -> dict | None:
        allowed = ("name", "share_url", "password", "target_path", "cron", "interval_minutes", "hours", "enabled")
        sets, args = [], []
        for k in allowed:
            if k in f and f[k] is not None:
                sets.append(f"{k}=?")
                args.append(int(f[k]) if k in ("interval_minutes", "enabled") else f[k])
        if sets:
            self._exec(f"UPDATE subscription SET {','.join(sets)} WHERE id=?", (*args, sub_id))
        return self.sub_get(sub_id)

    def sub_delete(self, sub_id: str) -> None:
        run_ids = [r["id"] for r in self._all("SELECT id FROM run WHERE sub_id=?", (sub_id,))]
        for rid in run_ids:
            self._exec("DELETE FROM run_item WHERE run_id=?", (rid,))
        self._exec("DELETE FROM run WHERE sub_id=?", (sub_id,))
        self._exec("DELETE FROM file_state WHERE sub_id=?", (sub_id,))
        self._exec("DELETE FROM subscription WHERE id=?", (sub_id,))

    # ---- 文件状态 ----
    def states_get(self, sub_id: str) -> dict[str, dict]:
        rows = self._all("SELECT rel,size,sig FROM file_state WHERE sub_id=?", (sub_id,))
        return {r["rel"]: r for r in rows}

    def states_put(self, sub_id: str, rows: list[tuple[str, int, str]]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT INTO file_state(sub_id,rel,size,sig) VALUES(?,?,?,?) "
                "ON CONFLICT(sub_id,rel) DO UPDATE SET size=excluded.size, sig=excluded.sig",
                [(sub_id, rel, size, sig) for rel, size, sig in rows],
            )
            self._conn.commit()

    # ---- 运行记录 ----
    def run_start(self, sub_id: str, dry: bool) -> str:
        run_id = uuid.uuid4().hex[:12]
        self._exec(
            "INSERT INTO run(id,sub_id,dry,status,started_at) VALUES(?,?,?,?,?)",
            (run_id, sub_id, 1 if dry else 0, "running", int(time.time())),
        )
        return run_id

    def run_finish(self, run_id: str, status: str, counts: dict, message: str = "") -> None:
        self._exec(
            "UPDATE run SET status=?, finished_at=?, total=?, added=?, overwritten=?, "
            "skipped=?, failed=?, message=? WHERE id=?",
            (
                status, int(time.time()), counts.get("total", 0), counts.get("added", 0),
                counts.get("overwritten", 0), counts.get("skipped", 0), counts.get("failed", 0),
                message[:2000], run_id,
            ),
        )
        row = self._one("SELECT sub_id FROM run WHERE id=?", (run_id,))
        if row:
            self._trim_runs(row["sub_id"])

    def _trim_runs(self, sub_id: str) -> None:
        old = self._all(
            "SELECT id FROM run WHERE sub_id=? ORDER BY started_at DESC LIMIT -1 OFFSET ?",
            (sub_id, KEEP_RUNS_PER_SUB),
        )
        for r in old:
            self._exec("DELETE FROM run_item WHERE run_id=?", (r["id"],))
            self._exec("DELETE FROM run WHERE id=?", (r["id"],))

    def run_items_add(self, run_id: str, rows: list[tuple[str, str, str, int, str]]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT INTO run_item(run_id,rel,action,status,size,error) VALUES(?,?,?,?,?,?)",
                [(run_id, *r) for r in rows],
            )
            self._conn.commit()

    def runs_list(self, sub_id: str, limit: int = 20) -> list[dict]:
        return self._all(
            "SELECT * FROM run WHERE sub_id=? ORDER BY started_at DESC LIMIT ?", (sub_id, limit)
        )

    def run_get(self, run_id: str) -> dict | None:
        run = self._one("SELECT * FROM run WHERE id=?", (run_id,))
        if run:
            run["items"] = self._all("SELECT rel,action,status,size,error FROM run_item WHERE run_id=? ORDER BY id", (run_id,))
        return run

    def runs_interrupted(self) -> int:
        cur = self._exec(
            "UPDATE run SET status='failed', finished_at=?, message='程序重启，运行被中断' WHERE status='running'",
            (int(time.time()),),
        )
        return cur.rowcount
