"""SQLite 持久化层。"""
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH = os.path.join(DATA_DIR, "tvbox.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

# 容器重启后本地库是空的：先尝试从对象存储拉回快照（必须在建立连接前）
try:
    import backup as _backup
    _backup.restore_if_needed(DB_PATH)
except Exception as _e:      # 备份模块异常不应阻断启动
    print(f"[backup] 初始化跳过：{_e}", flush=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    api_key     TEXT UNIQUE NOT NULL,
    api         TEXT NOT NULL,
    name        TEXT,
    raw_name    TEXT,
    type        INTEGER DEFAULT 1,
    origin      TEXT,
    status      TEXT DEFAULT 'unknown',
    latency     INTEGER,
    total       INTEGER,
    sample      TEXT,
    score       REAL DEFAULT 0,
    searchable  INTEGER DEFAULT 0,
    https       INTEGER DEFAULT 0,
    note        TEXT,
    first_seen  INTEGER,
    checked_at  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_sites_score ON sites(score DESC);
CREATE INDEX IF NOT EXISTS idx_sites_status ON sites(status);

CREATE TABLE IF NOT EXISTS scans (
    id        TEXT PRIMARY KEY,
    mode      TEXT,
    status    TEXT,
    started   INTEGER,
    finished  INTEGER,
    total     INTEGER DEFAULT 0,
    probed    INTEGER DEFAULT 0,
    alive     INTEGER DEFAULT 0,
    configs   INTEGER DEFAULT 0,
    msg       TEXT
);

CREATE TABLE IF NOT EXISTS seeds (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    url     TEXT UNIQUE,
    kind    TEXT,
    note    TEXT,
    enabled INTEGER DEFAULT 1,
    added   INTEGER
);

CREATE TABLE IF NOT EXISTS settings (
    k TEXT PRIMARY KEY,
    v TEXT
);

CREATE TABLE IF NOT EXISTS lives (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    url         TEXT UNIQUE NOT NULL,
    name        TEXT,
    kind        TEXT,
    channels    INTEGER DEFAULT 0,
    groups      TEXT,
    latency     INTEGER,
    stream_ok   REAL DEFAULT 0,
    score       REAL DEFAULT 0,
    status      TEXT DEFAULT 'unknown',
    note        TEXT,
    origin      TEXT,
    checked_at  INTEGER,
    first_seen  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_lives_score ON lives(score DESC);

CREATE TABLE IF NOT EXISTS repos (
    full_name   TEXT PRIMARY KEY,
    branch      TEXT,
    crawled_at  INTEGER,
    files       INTEGER DEFAULT 0,
    found       INTEGER DEFAULT 0,
    ok          INTEGER DEFAULT 1
);
"""


class Store:
    def __init__(self, path: str = DB_PATH):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.commit()

    # ---------- settings ----------
    def get_setting(self, k: str, default: Any = None) -> Any:
        with self.lock:
            row = self.conn.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["v"])
        except Exception:
            return row["v"]

    def set_setting(self, k: str, v: Any):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (k, json.dumps(v, ensure_ascii=False)),
            )
            self.conn.commit()

    def get_settings_all(self) -> Dict[str, Any]:
        with self.lock:
            rows = self.conn.execute("SELECT k, v FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                out[r["k"]] = json.loads(r["v"])
            except Exception:
                out[r["k"]] = r["v"]
        return out

    # ---------- seeds ----------
    def seed_count(self) -> int:
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) c FROM seeds").fetchone()["c"]

    def add_seed(self, url: str, kind: str = "config", note: str = ""):
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO seeds(url,kind,note,enabled,added) VALUES(?,?,?,1,?)",
                (url.strip(), kind, note, int(time.time())),
            )
            self.conn.commit()

    def list_seeds(self) -> List[Dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM seeds ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def delete_seed(self, sid: int):
        with self.lock:
            self.conn.execute("DELETE FROM seeds WHERE id=?", (sid,))
            self.conn.commit()

    def toggle_seed(self, sid: int, enabled: bool):
        with self.lock:
            self.conn.execute("UPDATE seeds SET enabled=? WHERE id=?", (1 if enabled else 0, sid))
            self.conn.commit()

    # ---------- sites ----------
    def upsert_site(self, api_key: str, api: str, name: str, raw_name: str,
                    stype: int, origin: str) -> bool:
        """返回是否为新发现的源。"""
        now = int(time.time())
        with self.lock:
            row = self.conn.execute("SELECT id, origin FROM sites WHERE api_key=?", (api_key,)).fetchone()
            if row:
                origins = set((row["origin"] or "").split("|"))
                origins.add(origin)
                self.conn.execute(
                    "UPDATE sites SET api=?, name=?, raw_name=?, type=?, origin=? WHERE api_key=?",
                    (api, name or row["name"], raw_name, stype,
                     "|".join(sorted(x for x in origins if x))[:400], api_key),
                )
                return False
            self.conn.execute(
                "INSERT INTO sites(api_key,api,name,raw_name,type,origin,status,first_seen)"
                " VALUES(?,?,?,?,?,?,'unknown',?)",
                (api_key, api, name, raw_name, stype, origin, now),
            )
            return True

    def update_probe(self, api_key: str, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [int(time.time()), api_key]
        with self.lock:
            self.conn.execute(f"UPDATE sites SET {cols}, checked_at=? WHERE api_key=?", vals)
            self.conn.commit()

    def pending_sites(self, limit: int = 5000) -> List[Dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM sites ORDER BY (status='alive') DESC, id LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def list_sites(self, status: Optional[str] = None, q: str = "", sort: str = "score",
                   limit: int = 100, offset: int = 0) -> Dict:
        where, args = [], []
        if status and status != "all":
            if status == "alive":
                where.append("status='alive'")
            else:
                where.append("status=?")
                args.append(status)
        if q:
            where.append("(name LIKE ? OR api LIKE ?)")
            args += [f"%{q}%", f"%{q}%"]
        w = ("WHERE " + " AND ".join(where)) if where else ""
        order = {
            "score": "score DESC, latency ASC",
            "latency": "latency ASC, score DESC",
            "total": "total DESC, score DESC",
            "new": "first_seen DESC",
        }.get(sort, "score DESC, latency ASC")
        with self.lock:
            total = self.conn.execute(f"SELECT COUNT(*) c FROM sites {w}", args).fetchone()["c"]
            rows = self.conn.execute(
                f"SELECT * FROM sites {w} ORDER BY {order} LIMIT ? OFFSET ?",
                args + [limit, offset],
            ).fetchall()
        return {"total": total, "items": [dict(r) for r in rows]}

    def stats(self) -> Dict:
        with self.lock:
            rows = self.conn.execute("SELECT status, COUNT(*) c FROM sites GROUP BY status").fetchall()
            by = {r["status"]: r["c"] for r in rows}
            total = sum(by.values())
            avg = self.conn.execute(
                "SELECT AVG(latency) a FROM sites WHERE status='alive' AND latency IS NOT NULL"
            ).fetchone()["a"]
            top = self.conn.execute(
                "SELECT name, score, latency, total FROM sites WHERE status='alive' ORDER BY score DESC LIMIT 1"
            ).fetchone()
            searches = self.conn.execute(
                "SELECT COUNT(*) c FROM sites WHERE status='alive' AND searchable=1"
            ).fetchone()["c"]
            last = self.conn.execute(
                "SELECT * FROM scans WHERE status='done' ORDER BY started DESC LIMIT 1"
            ).fetchone()
            sum_total = self.conn.execute(
                "SELECT SUM(total) s FROM sites WHERE status='alive'"
            ).fetchone()["s"]
        return {
            "total": total,
            "alive": by.get("alive", 0),
            "empty": by.get("empty", 0),
            "blocked": by.get("blocked", 0),
            "dead": by.get("dead", 0),
            "invalid": by.get("invalid", 0),
            "unknown": by.get("unknown", 0),
            "avg_latency": round(avg) if avg else None,
            "searchable": searches,
            "library": sum_total or 0,
            "best": dict(top) if top else None,
            "last_scan": dict(last) if last else None,
        }

    def top_sites(self, n: int = 10) -> List[Dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM sites WHERE status='alive' ORDER BY score DESC, latency ASC LIMIT ?", (n,)
            ).fetchall()
        return [dict(r) for r in rows]

    def export_sites(self, limit: int = 200, min_score: float = 0) -> List[Dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM sites WHERE status='alive' AND score>=? ORDER BY score DESC, latency ASC LIMIT ?",
                (min_score, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def reset_probe_status(self):
        with self.lock:
            self.conn.execute("UPDATE sites SET status='unknown'")
            self.conn.commit()

    # ---------- lives ----------
    def upsert_live(self, url: str, name: str, kind: str, origin: str) -> bool:
        now = int(time.time())
        with self.lock:
            row = self.conn.execute("SELECT id FROM lives WHERE url=?", (url,)).fetchone()
            if row:
                return False
            self.conn.execute(
                "INSERT INTO lives(url,name,kind,origin,status,first_seen) VALUES(?,?,?,?,'unknown',?)",
                (url, name, kind, origin, now),
            )
            return True

    def update_live(self, url: str, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE lives SET {cols}, checked_at=? WHERE url=?",
                              list(fields.values()) + [int(time.time()), url])
            self.conn.commit()

    def list_lives(self, status: str = "all", q: str = "", limit: int = 100, offset: int = 0) -> Dict:
        where, args = [], []
        if status and status != "all":
            where.append("status=?")
            args.append(status)
        if q:
            where.append("(name LIKE ? OR url LIKE ?)")
            args += [f"%{q}%", f"%{q}%"]
        w = ("WHERE " + " AND ".join(where)) if where else ""
        with self.lock:
            total = self.conn.execute(f"SELECT COUNT(*) c FROM lives {w}", args).fetchone()["c"]
            rows = self.conn.execute(
                f"SELECT * FROM lives {w} ORDER BY score DESC, channels DESC LIMIT ? OFFSET ?",
                args + [limit, offset],
            ).fetchall()
        return {"total": total, "items": [dict(r) for r in rows]}

    def live_stats(self) -> Dict:
        with self.lock:
            rows = self.conn.execute("SELECT status, COUNT(*) c FROM lives GROUP BY status").fetchall()
            by = {r["status"]: r["c"] for r in rows}
            ch = self.conn.execute("SELECT SUM(channels) s FROM lives WHERE status='alive'").fetchone()["s"]
        return {"total": sum(by.values()), "alive": by.get("alive", 0),
                "dead": by.get("dead", 0), "channels": ch or 0}

    def export_lives(self, limit: int = 60) -> List[Dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM lives WHERE status='alive' AND channels>0 ORDER BY score DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- repos cache ----------
    def repo_crawled(self, full_name: str, ttl: int = 86400) -> bool:
        with self.lock:
            row = self.conn.execute("SELECT crawled_at FROM repos WHERE full_name=?", (full_name,)).fetchone()
        return bool(row and time.time() - (row["crawled_at"] or 0) < ttl)

    def mark_repo(self, full_name: str, branch: str, files: int, found: int, ok: bool = True):
        with self.lock:
            self.conn.execute(
                "INSERT INTO repos(full_name,branch,crawled_at,files,found,ok) VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(full_name) DO UPDATE SET crawled_at=excluded.crawled_at,"
                " files=excluded.files, found=excluded.found, ok=excluded.ok",
                (full_name, branch, int(time.time()), files, found, 1 if ok else 0),
            )
            self.conn.commit()

    # ---------- scans ----------
    def create_scan(self, sid: str, mode: str, total: int = 0, configs: int = 0):
        with self.lock:
            self.conn.execute(
                "INSERT INTO scans(id,mode,status,started,total,configs) VALUES(?,?,'running',?,?,?)",
                (sid, mode, int(time.time()), total, configs),
            )
            self.conn.commit()

    def update_scan(self, sid: str, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE scans SET {cols} WHERE id=?", list(fields.values()) + [sid])
            self.conn.commit()

    def mark_stale_scans(self):
        """服务重启时，把残留的 running 任务标记为中断。"""
        with self.lock:
            self.conn.execute("UPDATE scans SET status='stopped', finished=? WHERE status='running'",
                              (int(time.time()),))
            self.conn.commit()

    def list_scans(self, limit: int = 30) -> List[Dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM scans ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


store = Store()
