#!/usr/bin/env python3
"""Restore a Tabchi backup archive (data-only or full) onto THIS server.

Two entry points:
  - CLI:    python3 tabchi_restore.py <archive.tar.gz> [--dry-run] [--apply]
  - Bot:    `plan(archive)` validates + inspects, `apply_async(plan)` hands the
            swap to a detached helper that stops the bot, swaps data/ and
            restarts it (the swap must outlive the bot process).

Archive layouts (built by tabchi_backup.py):
    CODE archive  tabchi_code_<ver>_<stamp>.tar.gz : tabchi/ + etc/ + restore.sh + tabchi_cli + MANIFEST.txt
    DB archive    tabchi_db_<stamp>.tar.gz         : data/ (tabchi.db snapshot + sessions) + MANIFEST.txt
    LEGACY full   tabchi_backup_<stamp>.tar.gz     : tabchi/ + data/ + etc/ + ... (both in one)
`plan()` detects the kind from the members; `apply_plan(full=True)` installs code, data is swapped
whenever the archive has data/.

Safety rules:
  * The live data/ is never deleted. It is MOVED to data.broken-<stamp> (and
    pruned to the newest RESTORE_KEEP copies) so a bad restore can be undone
    by moving the folder back.
  * The archive is unpacked into a private staging dir next to data/ (0700),
    inspected, and only then swapped in with a rename (atomic on one fs).
  * The archive contains the bot token and every account's session: treat it
    as a secret and never log its contents.
"""
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time

# Install dir: TABCHI_HOME (set by the `tabchi` CLI, which may target another
# dir) wins, else the directory this module lives in.
SRC = os.path.realpath(os.environ.get("TABCHI_HOME") or os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(SRC, "data")
STAMP_RE = re.compile(r"\d{8}_\d{6}")
RESTORE_KEEP = 3  # keep newest 3 data.broken-* rollback copies
UNIT = "tabchi-new"
STATUS_FILE = os.path.join(SRC, "backups", "restore_status.json")
SELF = os.path.abspath(__file__)

log = logging.getLogger("tabchi.restore")


# ----------------------------------------------------------------- helpers
def _tehran(ts=None):
    try:
        from datetime import datetime
        import pytz
        tz = pytz.timezone("Asia/Tehran")
        return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=tz).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts if ts is not None else time.time()))


def _write_status(**kw):
    """Persist the last restore outcome so the bot can show it after restart."""
    kw["ts"] = time.time()
    kw["when"] = _tehran()
    try:
        os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
        with open(STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(kw, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("status write failed: %s", e)


def read_status():
    try:
        with open(STATUS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _is_sqlite(path):
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except Exception:
        return False


def _db_info(path):
    """Return (ok, info_dict): integrity_check + kv row count, read-only."""
    out = {"size": os.path.getsize(path)}
    try:
        c = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
        try:
            out["integrity"] = c.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            out["tables"] = len(tables)
            out["kv_rows"] = 0
            if "kv" in tables:
                out["kv_rows"] = c.execute("select count(*) from kv").fetchone()[0]
        finally:
            c.close()
        return out["integrity"] == "ok", out
    except Exception as e:
        out["error"] = str(e)
        return False, out


def _session_info(path):
    """Return (ok, entities_count) for a Telethon .session file, read-only."""
    try:
        c = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
        try:
            integ = c.execute("PRAGMA integrity_check").fetchone()[0]
            try:
                n = c.execute("select count(*) from entities").fetchone()[0]
            except Exception:
                n = -1
        finally:
            c.close()
        return integ == "ok", n
    except Exception:
        return False, -1


def _safe_members(tf):
    """Yield only regular files/dirs whose path stays inside the staging dir
    (blocks ../ and absolute paths from a crafted archive)."""
    for m in tf.getmembers():
        name = m.name.lstrip("./")
        if not name or name.startswith("/") or ".." in name.split("/"):
            continue
        if m.isreg() or m.isdir():
            yield m, name


def _prune_old_data_dirs():
    """Keep only the newest RESTORE_KEEP data.broken-* rollback copies."""
    removed = 0
    try:
        base = os.path.dirname(DATA)
        olds = [os.path.join(base, d) for d in os.listdir(base)
                if d.startswith("data.broken-") and os.path.isdir(os.path.join(base, d))]
        olds.sort(key=os.path.getmtime, reverse=True)
        for p in olds[RESTORE_KEEP:]:
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
            log.info("pruned old rollback copy: %s", os.path.basename(p))
    except Exception as e:
        log.warning("prune failed: %s", e)
    return removed


# ----------------------------------------------------------------- plan
def plan(archive):
    """Validate the archive and describe what a restore would do. Nothing is written.

    Returns dict: ok, error, kind ('code'|'db'|'full'), created, host, files, sessions,
    session_ok, db (dict or None for code-only), size_bytes.
    """
    archive = os.path.abspath(archive)
    if not os.path.isfile(archive):
        return {"ok": False, "error": "فایل بکاپ پیدا نشد."}
    try:
        with tarfile.open(archive, "r:*") as tf:
            names = [n for _, n in _safe_members(tf)]
    except Exception as e:
        return {"ok": False, "error": "فایل بکاپ معتبر نیست (tar.gz نیست): %s" % e}
    has_data = any(n == "data" or n.startswith("data/") for n in names)
    has_code = any(n.rstrip("/") == "tabchi/Tapchi.py" for n in names)
    if not has_data and not has_code:
        return {"ok": False, "error": "این فایل بکاپ تبچی نیست (نه data/ دارد نه tabchi/)."}
    kind = "full" if (has_data and has_code) else ("code" if has_code else "db")

    out = {"ok": True, "archive": archive, "size_bytes": os.path.getsize(archive),
           "kind": kind, "created": None, "host": None, "version": None,
           "files": 0, "sessions": 0, "session_ok": 0, "db": None}
    m = STAMP_RE.search(os.path.basename(archive))
    if m:
        out["created"] = "%s-%s-%s %s:%s:%s" % (m.group(0)[:4], m.group(0)[4:6], m.group(0)[6:8],
                                                m.group(0)[9:11], m.group(0)[11:13], m.group(0)[13:15])
    with tempfile.TemporaryDirectory(prefix="tabchi_plan_") as td:
        try:
            with tarfile.open(archive, "r:*") as tf:
                for mem, name in _safe_members(tf):
                    if name == "MANIFEST.txt":
                        try:
                            txt = tf.extractfile(mem).read().decode("utf-8", "replace")
                            for line in txt.splitlines():
                                if line.startswith("host:"):
                                    out["host"] = line.split(":", 1)[1].strip()
                                if line.startswith("version:"):
                                    out["version"] = line.split(":", 1)[1].strip()
                        except Exception:
                            pass
                    if not (name.startswith("data/") or name.startswith("tabchi/")):
                        continue
                    if mem.isdir():
                        continue
                    if name.startswith("tabchi/"):
                        out["files"] += 1
                        continue
                    out["files"] += 1
                    base = os.path.basename(name)
                    if base.endswith(".session"):
                        out["sessions"] += 1
                    elif base == "tabchi.db":
                        p = os.path.join(td, "tabchi.db")
                        with tf.extractfile(mem) as src, open(p, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        okc, info = _db_info(p)
                        out["db"] = info
                        out["db"]["ok"] = okc
        except Exception as e:
            return {"ok": False, "error": "خواندن بکاپ ناموفق بود: %s" % e}
    if has_data:
        if out["db"] is None:
            return {"ok": False, "error": "بکاپ فایل tabchi.db ندارد؛ ریستور دیتا ممکن نیست."}
        if not out["db"].get("ok"):
            return {"ok": False, "error": "دیتابیس داخل بکاپ خراب است (integrity_check): %s"
                    % out["db"].get("integrity")}
    return out


def _stage(archive):
    """Unpack data/ (+ tabchi/ for a full restore) into a private staging dir
    next to data/ so the final swap is a same-filesystem rename."""
    stage = os.path.join(SRC, ".restore_stage_%d" % os.getpid())
    if os.path.exists(stage):
        shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage, mode=0o700)
    with tarfile.open(archive, "r:*") as tf:
        for mem, name in _safe_members(tf):
            if name == "data" or name.startswith("data/") \
                    or name == "tabchi" or name.startswith("tabchi/"):
                tf.extract(mem, stage, filter="data")
    ddir = os.path.join(stage, "data")
    if os.path.isdir(ddir) and os.path.exists(os.path.join(ddir, "tabchi.db")):
        for side in ("tabchi.db-wal", "tabchi.db-shm"):
            try:
                os.remove(os.path.join(ddir, side))
            except OSError:
                pass
        os.chmod(os.path.join(ddir, "tabchi.db"), 0o600)
        sdir = os.path.join(ddir, "sessions")
        if os.path.isdir(sdir):
            for n in os.listdir(sdir):
                if n.endswith(".session"):
                    try:
                        os.chmod(os.path.join(sdir, n), 0o600)
                    except OSError:
                        pass
    elif not os.path.isdir(os.path.join(stage, "tabchi")):
        shutil.rmtree(stage, ignore_errors=True)
        raise RuntimeError("staged archive has neither data/ nor tabchi/")
    return stage


def _systemctl(*args):
    try:
        r = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=90)
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()
    except Exception as e:
        return False, str(e)


def apply_plan(p, full=False, do_restart=True):
    """Perform the restore on this server. The bot MUST be stopped already
    (or do_restart handles it). Returns (ok, info_dict)."""
    if not p or not p.get("ok"):
        return False, {"error": (p or {}).get("error", "plan نامعتبر")}
    archive = p["archive"]
    stage = None
    old_data = None
    # unique rollback dir: same-second restores would otherwise collide
    stamp = time.strftime("%Y%m%d_%H%M%S")
    old_data = DATA + ".broken-" + stamp
    n = 1
    while os.path.exists(old_data):
        n += 1
        old_data = DATA + ".broken-%s_%d" % (stamp, n)
    info = {"started": _tehran(), "kind": "full" if full else "data", "archive": os.path.basename(archive)}
    try:
        _prune_old_data_dirs()
        stage = _stage(archive)
        new_data = os.path.join(stage, "data")
        has_data = os.path.isdir(new_data) and os.path.exists(os.path.join(new_data, "tabchi.db"))
        # the LIVE data/ must exist too — a fresh install may not have it yet;
        # in that case there is nothing to keep and we just move the staged data in
        has_live = os.path.isdir(DATA)
        if has_data and not has_live:
            os.makedirs(DATA)
            info["fresh_data_dir"] = True
        if has_data:
            ok, dbi = _db_info(os.path.join(new_data, "tabchi.db"))
            if not ok:
                raise RuntimeError("staged tabchi.db integrity_check failed: %s" % dbi)
            # --- swap (atomic renames on one filesystem) ---
            os.rename(DATA, old_data)
            try:
                os.rename(new_data, DATA)
            except OSError:
                os.rename(old_data, DATA)  # put it back
                raise
            info["rollback_copy"] = os.path.basename(old_data)
            info["pruned"] = _prune_old_data_dirs()
        else:
            info["data_swapped"] = False
        if full or not has_data:
            code_dir = os.path.join(stage, "tabchi")
            n = 0
            if os.path.isdir(code_dir):
                for name in os.listdir(code_dir):
                    src = os.path.join(code_dir, name)
                    dst = os.path.join(SRC, name)
                    if os.path.isdir(src) or os.path.islink(src):
                        continue
                    shutil.copy2(src, dst)
                    n += 1
                if os.path.exists(os.path.join(SRC, "tabchi_restore.py")):
                    os.chmod(os.path.join(SRC, "tabchi_restore.py"), 0o755)
            info["code_files"] = n
        if has_data:
            ok, dbi = _db_info(os.path.join(DATA, "tabchi.db"))
            info["db_ok"] = ok
            info["kv_rows"] = dbi.get("kv_rows")
        else:
            info["db_ok"] = None
        ns = nok = 0
        sdir = os.path.join(DATA, "sessions")
        if has_data and os.path.isdir(sdir):
            for n in os.listdir(sdir):
                if n.endswith(".session"):
                    ns += 1
                    ok_s, _ = _session_info(os.path.join(sdir, n))
                    nok += 1 if ok_s else 0
        info["sessions"], info["sessions_ok"] = ns, nok
        if do_restart:
            ok, msg = _systemctl("restart", UNIT)
            info["restarted"] = ok
            if not ok:
                info["restart_error"] = msg[:300]
        info["ok"] = (info.get("db_ok") is not False) and (not do_restart or info.get("restarted"))
        info["finished"] = _tehran()
        _write_status(**info)
        return info["ok"], info
    except Exception as e:
        info["ok"] = False
        info["error"] = str(e)
        info["finished"] = _tehran()
        if old_data and not os.path.exists(DATA) and os.path.isdir(old_data):
            try:
                os.rename(old_data, DATA)
                info["rolled_back"] = True
            except Exception as e2:
                info["rollback_error"] = str(e2)
        _write_status(**info)
        return False, info
    finally:
        if stage and os.path.isdir(stage):
            shutil.rmtree(stage, ignore_errors=True)


def spawn_helper(archive, full=False):
    """Detach a helper that stops the bot, swaps data/, restarts it and reports
    via STATUS_FILE. Called from inside the running bot, so the helper must
    outlive the bot: setsid + its own log file."""
    os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
    _write_status(state="running", started=_tehran())
    cmd = [sys.executable, SELF, archive, "--apply", "--no-restart"]
    if full:
        cmd.append("--full")
    log_path = os.path.join(SRC, "backups", "restore.log")
    try:
        with open(log_path, "ab") as lf:
            subprocess.Popen([sys.executable, "-c", HELPER, SRC, archive, "1" if full else "0", UNIT],
                             stdout=lf, stderr=lf, stdin=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        return True, log_path
    except Exception as e:
        _write_status(state="failed", error="spawn failed: %s" % e)
        return False, str(e)


# The helper is a separate interpreter (its own session, survives the bot):
# stop unit -> restore -> start unit. Kept as a string so it never imports the
# bot's modules; it imports tabchi_restore by path.
HELPER = r"""
import os, subprocess, sys, time
src, archive, full, unit = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4]
sys.path.insert(0, src)
os.chdir(src)
import tabchi_restore as R

def log(msg):
    with open(os.path.join(src, "backups", "restore.log"), "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))

log("helper start (pid %d): stopping %s" % (os.getpid(), unit))
try:
    subprocess.run(["systemctl", "stop", unit], capture_output=True, timeout=120)
    time.sleep(1.5)
    log("unit stopped; planning")
    p = R.plan(archive)
    if not p.get("ok"):
        R._write_status(state="failed", error=p.get("error"))
        log("plan failed: %s" % p.get("error"))
    else:
        ok, info = R.apply_plan(p, full=full, do_restart=False)
        log("restore applied ok=%s" % ok)
finally:
    subprocess.run(["systemctl", "start", unit], capture_output=True, timeout=120)
    log("unit started; helper exit")
"""


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Restore a Tabchi backup on this server")
    ap.add_argument("archive", help="tabchi_backup_*.tar.gz")
    ap.add_argument("--apply", action="store_true", help="actually restore (default: dry-run)")
    ap.add_argument("--full", action="store_true", help="also restore the code files from the archive")
    ap.add_argument("--no-restart", action="store_true", help="do not restart the unit after the swap")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = plan(a.archive)
    if not p["ok"]:
        print("❌", p["error"])
        sys.exit(1)
    kind = "کامل (کد+دیتا)" if p["kind"] == "full" else "دیتا"
    print("بکاپ: %s\nنوع: %s | ساخته‌شده: %s | سرور: %s\nفایل‌ها: %d | سشن‌ها: %d\ndb: integrity=%s kv=%d"
          % (os.path.basename(p["archive"]), kind, p["created"], p["host"],
             p["files"], p["sessions"], p["db"]["integrity"], p["db"]["kv_rows"]))
    if not a.apply:
        print("\n(dry-run — هیچ چیزی تغییر نکرد. برای اجرا: --apply)")
        return
    ok, info = apply_plan(p, full=a.full, do_restart=not a.no_restart)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
