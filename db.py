# -*- coding: utf-8 -*-
"""
db.py — SQLite backing store for every JSON file the bot used to write.

Design: drop-in READ/WRITE layer with the SAME semantics as before.
- Every former JSON file becomes ONE row in the `kv` table: key = logical
  filename (e.g. "data/balances_tapchi.json"), value = JSON text.
- Atomicity: SQLite transactions + WAL mode -> no torn files, no race
  between read-modify-write of two handlers (guarded by a process-wide
  re-entrant lock, mirroring the old threading behaviour).
- The old per-file JSON files remain on disk ONLY as import/export
  artifacts; runtime never touches them.
- Fallback: if the DB is missing/locked, callers behave exactly like the
  old "file missing" branch (empty dict/list) instead of crashing the bot.

One DB: data/tabchi.db (WAL). Backups already zip the whole data/ tree,
so the DB is included; backup.py additionally does a proper
`VACUUM INTO` snapshot copy so the live DB is never torn (same trick as
the .session copies).
"""

import json
import logging
import os
import sqlite3
import threading
import contextlib

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "tabchi.db")

# One process-wide lock: SQLite serializes writers anyway, but the lock
# also protects the read-modify-write pattern used by callers that do
# load -> mutate -> save across statements.
_lock = threading.RLock()

_conn = None


def _connect():
    """Open (once) the shared connection in WAL mode."""
    global _conn
    if _conn is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.execute(
            "CREATE TABLE IF NOT EXISTS kv ("
            " k TEXT PRIMARY KEY,"
            " v TEXT NOT NULL,"
            " updated_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        _conn.commit()
    return _conn


@contextlib.contextmanager
def transaction():
    """Explicit multi-statement transaction: `with db.transaction(): ...`"""
    with _lock:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


# ---------------------------------------------------------------------------
# core kv API — the JSON-file replacement
# ---------------------------------------------------------------------------

def _key(store: str) -> str:
    """Normalize a store key.

    Callers may pass absolute paths (os.path.join(DATA_DIR, ...) yields
    /root/tabchi_new/data/x.json); the canonical DB keys are the relative
    forms used by the migration ("data/x.json", "known_users.json", ...).
    """
    if os.path.isabs(store):
        rel = os.path.relpath(store, BASE_DIR)
        if not rel.startswith(".."):
            return rel
    return store


def load(store: str, default):
    """Read one store (former JSON file) -> parsed object, or `default`."""
    store = _key(store)
    with _lock:
        try:
            row = _connect().execute(
                "SELECT v FROM kv WHERE k = ?", (store,)
            ).fetchone()
            if row is None:
                return default
            return json.loads(row[0])
        except Exception:
            return default


def save(store: str, data) -> bool:
    """Write one store atomically. Returns True on success."""
    store = _key(store)
    payload = json.dumps(data, ensure_ascii=False)
    with _lock:
        try:
            _connect().execute(
                "INSERT INTO kv (k, v) VALUES (?, ?) "
                "ON CONFLICT(k) DO UPDATE SET v = excluded.v, "
                "updated_at = datetime('now')",
                (store, payload),
            )
            _connect().commit()
            return True
        except Exception:
            try:
                _connect().rollback()
            except Exception:
                pass
            return False


def delete(store: str) -> None:
    store = _key(store)
    with _lock:
        try:
            _connect().execute("DELETE FROM kv WHERE k = ?", (store,))
            _connect().commit()
        except Exception:
            pass


def keys():
    """All store names currently in the DB."""
    with _lock:
        try:
            return [r[0] for r in _connect().execute("SELECT k FROM kv")]
        except Exception:
            return []


def snapshot_copy(dest_path: str) -> bool:
    """Consistent copy of the live DB via VACUUM INTO (safe while bot runs)."""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)) or ".", exist_ok=True)
    try:
        for old in (dest_path, dest_path + "-wal", dest_path + "-shm"):
            if os.path.exists(old):
                os.remove(old)
        src_conn = sqlite3.connect(DB_PATH)
        try:
            src_conn.execute("VACUUM INTO ?", (dest_path,))
        finally:
            src_conn.close()
        return os.path.exists(dest_path) and os.path.getsize(dest_path) > 0
    except Exception as e:
        try:
            logging.getLogger(__name__).warning("snapshot_copy failed: %s" % e)
        except Exception:
            pass
        return False


def mtime(store: str):
    """updated_at as a float epoch (0.0 if missing) — ui_theme cache key."""
    store = _key(store)
    with _lock:
        try:
            row = _connect().execute(
                "SELECT updated_at FROM kv WHERE k = ?", (store,)
            ).fetchone()
            if row is None:
                return 0.0
            import datetime as _dt
            dt = _dt.datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
            return dt.replace(tzinfo=_dt.timezone.utc).timestamp()
        except Exception:
            return 0.0


# ---------------------------------------------------------------------------
# import / export — one-time migration + restore helpers
# ---------------------------------------------------------------------------

def import_json_file(path: str, store: str = None):
    """Import an old JSON file into the DB. Returns (store, ok)."""
    store = store or path.replace(os.sep, "/")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return store, save(store, data)
    except FileNotFoundError:
        return store, False
    except Exception:
        return store, False


def export_json_file(store: str, path: str) -> bool:
    """Write a store back out as JSON (for restore/inspection)."""
    data = load(store, None)
    if data is None:
        return False
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def snapshot_copy(dest_path: str) -> bool:
    """Consistent copy of the whole DB (for backup.py) via VACUUM INTO."""
    try:
        _connect().execute("VACUUM INTO ?", (dest_path,))
        return True
    except Exception:
        return False


def stats() -> dict:
    """Diagnostics: rows, total bytes, db size."""
    try:
        conn = _connect()
        n, b = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(v)),0) FROM kv"
        ).fetchone()
        return {
            "rows": n,
            "payload_bytes": b,
            "db_path": DB_PATH,
            "db_bytes": os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0,
        }
    except Exception as e:
        return {"error": str(e)}


# Logical store names — the old filenames, kept so logs/history stay familiar.
S_SUBSCRIPTIONS = "data/subscriptions.json"
S_BALANCES = "data/balances_tapchi.json"
S_ACCOUNTS = "data/tapchi_accounts.json"
S_BOT_USERS = "data/bot_users.json"
S_TICKETS = "data/tickets.json"
S_CLOCK_STATE = "data/clock_state.json"
S_CLOCK_FONT = "read_clock_font_for_user.json"
S_AUTO_REPLY = "data/auto_reply_status.json"
S_ACTIVE_SESSIONS = "data/auto_reply_active_sessions.json"
S_REPLIED_USERS = "replied_users.json"
S_NORMAL_MONSHI = "normal_monshi_messages.json"
S_TRIALS = "tapchi_trials.json"
S_CARD_CFG = "data/card_config.json"
S_CARD_REQ = "data/card_requests.json"
S_FORCED_JOIN = "data/forced_join.json"
S_REPORT_CFG = "data/report_config.json"
S_SHOP = "data/shop.json"
S_TON_CFG = "data/ton_config.json"
S_TON_DEPOSITS = "data/ton_deposits.json"
S_TON_RATES = "data/ton_rates.json"
S_UI_THEME = "data/ui_theme.json"
S_UI_CATALOG = "data/ui_button_catalog.json"
S_VERSION = "data/version.json"
S_PENDING_PAYMENTS = "data/pending_payments.json"
S_USER_SUBSCRIPTIONS = "data/user_subscriptions.json"
S_API = "api.json"
S_KNOWN_USERS = "known_users.json"
