"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known and not migrations and conn.execute(
        "SELECT 1 FROM service_metadata WHERE name='schema:domain'"
    ).fetchone():
        return
    applied = set()
    if known:
        applied = {row[0] for row in conn.execute('SELECT name FROM service_metadata')}
        if 'schema:domain' in applied and all(
            f'schema:{path.name}' in applied for path in migrations if path.is_file()
        ):
            return  # 已是最新：不要在每次连接上开写事务
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def connect(path=None, *, check_same_thread=True, synchronous=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        mode = synchronous or os.environ.get("SERVICE_SYNC", "normal")
        if mode.lower() in ("normal", "off"):
            conn.execute(f"PRAGMA synchronous={mode.upper()}")
        initialize(conn)
    except BaseException:
        conn.close()
        raise
    return conn


# Reuse one connection per (thread, database) so a read or command does not pay
# for a fresh connect and, more importantly, for an fsync on every commit.
# BEGIN/COMMIT still bracket each transaction, so callers see the same
# transactional semantics; only connection setup is amortised.
_POOL = threading.local()


def _pooled(path):
    key = str(Path(path) if path is not None else location())
    bucket = getattr(_POOL, 'connections', None)
    if bucket is None:
        bucket = _POOL.connections = {}
    conn = bucket.get(key)
    if conn is None:
        conn = bucket[key] = connect(path)
    return conn


@contextmanager
def transaction(path=None, *, write=True):
    conn = _pooled(path)
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
