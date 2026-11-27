"""本机数据库（docs/DESIGN.md 6.3）。

对话原文、轮次、「记住」和「忘掉」的排队、运行记录放在一个 SQLite 文件里（WAL 模式），
钩子、MCP 服务、后台进程可以同时打开。记忆文件（Markdown）只有后台进程写。
后台流程的进度（评测代码里的 kv、line_seen、逻辑时钟、统计）整体存成 kv 表里的一行 JSON，只有后台进程写。
"""
import json
import os
import sqlite3
import time
from datetime import datetime
from typing import Dict, List, Optional

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS messages (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT UNIQUE,
  ts TEXT NOT NULL,
  ts_epoch REAL,
  role TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'private',
  session_id TEXT NOT NULL DEFAULT '',
  turn_id TEXT NOT NULL DEFAULT '',
  cwd TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0,
  booked INTEGER NOT NULL DEFAULT 0,
  dedupe_key TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, seq);
CREATE INDEX IF NOT EXISTS messages_booked ON messages(booked, hidden);
CREATE TABLE IF NOT EXISTS turns (
  session_id TEXT NOT NULL,
  turn_id TEXT NOT NULL,
  opened_at TEXT NOT NULL,
  closed_at TEXT,
  PRIMARY KEY (session_id, turn_id)
);
CREATE TABLE IF NOT EXISTS requests (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0,
  done_at TEXT
);
CREATE TABLE IF NOT EXISTS forget_queue (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  topic TEXT NOT NULL,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  result TEXT
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job TEXT, logical_at TEXT, started_at TEXT, finished_at TEXT, status TEXT, detail TEXT
);
"""


def iso(t: Optional[datetime]) -> Optional[str]:
    return t.isoformat() if t else None


def parse(s: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(s) if s else None


class Database:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        self.conn = sqlite3.connect(path, timeout=3.0, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=3000")
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass  # 只读目录等情况：照常读
        try:
            self.conn.executescript(DDL)
            self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        except sqlite3.OperationalError:
            pass
        if new:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    # ---------------------------------------------------------------- 对话原文
    def add_message(self, role: str, text: str, ts: datetime, *, source="private", session_id="", turn_id="",
                    cwd="", dedupe_key: Optional[str] = None) -> Optional[str]:
        c = self.conn
        try:
            c.execute("BEGIN IMMEDIATE")
            cur = c.execute("INSERT INTO messages(ts, ts_epoch, role, source, session_id, turn_id, cwd, text, dedupe_key) "
                            "VALUES (?,?,?,?,?,?,?,?,?)",
                            (iso(ts), time.time(), role, source, session_id or "", turn_id or "", cwd or "", str(text), dedupe_key))
            seq = cur.lastrowid
            mid = f"m{seq}"
            c.execute("UPDATE messages SET id=? WHERE seq=?", (mid, seq))
            c.execute("COMMIT")
            return mid
        except sqlite3.IntegrityError:
            c.execute("ROLLBACK")
            return None
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
            raise

    def messages(self, *, include_hidden=False) -> List[dict]:
        q = "SELECT * FROM messages" + ("" if include_hidden else " WHERE hidden=0") + " ORDER BY seq"
        out = []
        for r in self.conn.execute(q):
            out.append({"seq": r["seq"], "id": r["id"], "ts": parse(r["ts"]), "role": r["role"], "text": r["text"],
                        "source": r["source"], "session_id": r["session_id"], "turn_id": r["turn_id"], "cwd": r["cwd"],
                        "booked": bool(r["booked"]), "hidden": bool(r["hidden"])})
        return out

    def has_message(self, dedupe_key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM messages WHERE dedupe_key=?", (dedupe_key,)).fetchone() is not None

    def turn_has_user(self, session_id: str, turn_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM messages WHERE session_id=? AND turn_id=? AND role='user'",
                                 (session_id, turn_id)).fetchone() is not None

    def mark_booked(self, ids: List[str]):
        if ids:
            self.conn.executemany("UPDATE messages SET booked=1 WHERE id=?", [(i,) for i in ids])

    def hide(self, ids: List[str]) -> int:
        n = 0
        for i in ids:
            n += self.conn.execute("UPDATE messages SET hidden=1, booked=1 WHERE id=? AND hidden=0", (i,)).rowcount
        return n

    def count_messages(self) -> Dict[str, int]:
        r = self.conn.execute("SELECT COUNT(*) AS n, SUM(booked=0 AND hidden=0) AS unbooked, SUM(hidden) AS hidden FROM messages").fetchone()
        return {"total": r["n"] or 0, "unbooked": r["unbooked"] or 0, "hidden": r["hidden"] or 0}

    # ---------------------------------------------------------------- 轮次
    def open_turn(self, session_id: str, turn_id: str, ts: datetime):
        self.conn.execute("INSERT OR IGNORE INTO turns(session_id, turn_id, opened_at) VALUES (?,?,?)", (session_id, turn_id, iso(ts)))

    def close_turn(self, session_id: str, turn_id: str, ts: datetime):
        c = self.conn
        if c.execute("UPDATE turns SET closed_at=? WHERE session_id=? AND turn_id=? AND closed_at IS NULL",
                     (iso(ts), session_id, turn_id)).rowcount == 0:
            c.execute("INSERT OR IGNORE INTO turns(session_id, turn_id, opened_at, closed_at) VALUES (?,?,?,?)",
                      (session_id, turn_id, iso(ts), iso(ts)))

    def close_stale_turns(self, session_id: str, ts: datetime) -> int:
        return self.conn.execute("UPDATE turns SET closed_at=? WHERE session_id=? AND closed_at IS NULL", (iso(ts), session_id)).rowcount

    def turns(self) -> Dict[tuple, dict]:
        return {(r["session_id"], r["turn_id"]): {"opened_at": parse(r["opened_at"]), "closed_at": parse(r["closed_at"])}
                for r in self.conn.execute("SELECT * FROM turns")}

    def open_turns(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM turns WHERE closed_at IS NULL").fetchone()[0]

    # ---------------------------------------------------------------- 「记住」排队
    def add_request(self, text: str, ts: datetime) -> int:
        return self.conn.execute("INSERT INTO requests(text, created_at) VALUES (?,?)", (text, iso(ts))).lastrowid

    def pending_requests(self) -> List[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM requests WHERE done=0 ORDER BY seq")]

    def finish_requests(self, seqs: List[int], ts: datetime):
        self.conn.executemany("UPDATE requests SET done=1, done_at=? WHERE seq=?", [(iso(ts), s) for s in seqs])

    # ---------------------------------------------------------------- 「忘掉」排队
    def add_forget(self, topic: str, ts: datetime) -> int:
        return self.conn.execute("INSERT INTO forget_queue(topic, created_at) VALUES (?,?)", (topic, iso(ts))).lastrowid

    def pending_forgets(self) -> List[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM forget_queue WHERE status='pending' ORDER BY seq")]

    def finish_forget(self, seq: int, status: str, result: str):
        self.conn.execute("UPDATE forget_queue SET status=?, result=? WHERE seq=?", (status, result, seq))

    def forget_row(self, seq: int) -> Optional[dict]:
        r = self.conn.execute("SELECT * FROM forget_queue WHERE seq=?", (seq,)).fetchone()
        return dict(r) if r else None

    # ---------------------------------------------------------------- kv 和运行记录
    def get(self, key: str, default=None):
        r = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def set(self, key: str, value):
        self.conn.execute("INSERT INTO kv(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, json.dumps(value, ensure_ascii=False)))

    def incr(self, key: str, by: int = 1) -> int:
        c = self.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            n = (json.loads(r["value"]) if r else 0) + by
            c.execute("INSERT INTO kv(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(n)))
            c.execute("COMMIT")
            return n
        except BaseException:
            c.execute("ROLLBACK")
            raise

    def add_run(self, job: str, logical_at: Optional[datetime], status: str, detail: dict, started: float):
        self.conn.execute("INSERT INTO runs(job, logical_at, started_at, finished_at, status, detail) VALUES (?,?,?,?,?,?)",
                          (job, iso(logical_at), datetime.fromtimestamp(started).isoformat(timespec="seconds"),
                           datetime.now().isoformat(timespec="seconds"), status, json.dumps(detail, ensure_ascii=False)))
        self.conn.execute("DELETE FROM runs WHERE id <= (SELECT MAX(id) FROM runs) - 2000")

    def recent_runs(self, n=10) -> List[dict]:
        return [dict(r) for r in self.conn.execute("SELECT job, logical_at, status, detail FROM runs ORDER BY id DESC LIMIT ?", (n,))]
