import json
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager

from ..core.config import Problem


class Store:
    """One host, multiple ASGI workers. No transaction is held over a network call."""

    def __init__(self, root):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root
        self.db = root / "chatbi.db"
        with self.tx() as conn:
            conn.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS chats (
              uid TEXT, chat TEXT, state TEXT DEFAULT '{}', lease TEXT, until REAL,
              PRIMARY KEY(uid,chat));
            CREATE TABLE IF NOT EXISTS artifacts (
              id TEXT PRIMARY KEY, uid TEXT, chat TEXT, name TEXT, created REAL);
            CREATE TABLE IF NOT EXISTS submissions (
              id TEXT PRIMARY KEY, uid TEXT, chat TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS audit (
              ts REAL, request_id TEXT, uid TEXT, chat TEXT, action TEXT, source TEXT,
              fingerprint TEXT, counts TEXT, duration_ms INTEGER, status TEXT);
            """)

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.db, timeout=5)) as db, db:
            yield db

    @contextmanager
    def session(self, key):
        token = uuid.uuid4().hex
        with self.tx() as db:
            db.execute("INSERT OR IGNORE INTO chats(uid,chat) VALUES(?,?)", key)
            if not db.execute(
                "UPDATE chats SET lease=?,until=? WHERE uid=? AND chat=? AND (lease IS NULL OR until<?)",
                (token, time.time() + 360, *key, time.time()),
            ).rowcount:
                raise Problem("当前会话仍在处理上一条请求，请稍后再试", "busy")
            state = json.loads(
                db.execute("SELECT state FROM chats WHERE uid=? AND chat=?", key).fetchone()[0]
            )
        try:
            yield state
        finally:
            with self.tx() as db:
                db.execute(
                    "UPDATE chats SET state=?,lease=NULL WHERE uid=? AND chat=? AND lease=?",
                    (json.dumps(state, ensure_ascii=False), *key, token),
                )

    def register(self, key, path):
        id = uuid.uuid4().hex
        with self.tx() as db:
            db.execute("INSERT INTO artifacts VALUES (?,?,?,?,?)", (id, *key, path.name, time.time()))
        return id

    def path(self, key, id):
        with self.tx() as db:
            row = db.execute(
                "SELECT name FROM artifacts WHERE uid=? AND chat=? AND id=?", (*key, id)
            ).fetchone()
        if not row or not (self.root / row[0]).is_file():
            raise Problem("文件不可用", "not_found")
        return self.root / row[0]

    def claim(self, key, id):
        with self.tx() as db:
            return db.execute(
                "INSERT OR IGNORE INTO submissions VALUES (?,?,?,'pending')", (id, *key)
            ).rowcount

    def finish(self, key, id, status):
        with self.tx() as db:
            db.execute(
                "UPDATE submissions SET status=? WHERE uid=? AND chat=? AND id=?", (status, *key, id)
            )

    def audit(self, key, req, action, source, fingerprint, counts, ms, status):
        with self.tx() as db:
            db.execute(
                "INSERT INTO audit VALUES (?,?,?,?,?,?,?,?,?,?)",
                (time.time(), req, *key, action, source, fingerprint, json.dumps(counts), int(ms), status),
            )
