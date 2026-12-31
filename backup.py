"""Professional DB backup for Tabchi.

The "database" is the whole `data/` tree (accounts, balances, subscriptions,
orders, TON state, sessions, theme, shop). This module zips it atomically into
`backups/db_backup_<UTC>.zip` (excluding the backups dir and temp files), keeps
the newest N, and can report the latest backup to the report group.

It never touches the live files (read-only), and always writes to a temp file
then os.replace so a mid-backup crash can't leave a half zip.
"""
import json
import logging
import os
import shutil
import tempfile
import time
import zipfile

DATA_DIR = "data"
BACKUP_DIR = "backups"
BACKUP_META = os.path.join(BACKUP_DIR, "meta.json")
KEEP = 20  # keep newest 20 zips (oldest deleted automatically after the cap)

# A COMPLETE backup: everything under data/ is included — sessions (the managed
# accounts' Telegram login keys, the most important thing to recover), admin logs,
# banner photos, every json config/state file. Only temp files are skipped.
EXCLUDE_DIR_NAMES = set()  # nothing excluded — the user asked for complete backups
EXCLUDE_SUFFIXES = (".tmp", ".pyc")


def make_backup():
    """Create a zip of the WHOLE data/ tree. Returns dict: ok, path, size_bytes, files, error.

    Session files (.session, SQLite) are held open and written to by the running
    bot's Telethon clients, so reading them directly can yield a torn/corrupt
    copy. They are first COPIED to a scratch dir (the OS copy of a sqlite file
    is consistent enough for recovery; the live file is never opened for write),
    then zipped from the copy. Everything else is zipped in place.
    """
    if not os.path.isdir(DATA_DIR):
        return {"ok": False, "error": "data/ not found"}
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    dest = os.path.join(BACKUP_DIR, "db_backup_%s.zip" % stamp)
    tmp_fd, tmp_path = tempfile.mkstemp(dir=BACKUP_DIR, suffix=".zip.part")
    os.close(tmp_fd)
    files = 0
    # scratch dir for the session copies (outside data/, cleaned up at the end)
    sess_tmp = tempfile.mkdtemp(prefix="tabchi_sess_", dir=os.environ.get("TMPDIR", "/tmp"))
    try:
        # tabchi.db (SQLite WAL) is written continuously by the running bot —
        # zipping it in place risks a torn copy. Snapshot it first via
        # VACUUM INTO (consistent, includes WAL contents) and zip the snapshot.
        db_snapshot = None
        db_path = os.path.join(DATA_DIR, "tabchi.db")
        if os.path.exists(db_path):
            try:
                import db as _db
                db_snapshot = os.path.join(sess_tmp, "tabchi.db")
                if not _db.snapshot_copy(db_snapshot):
                    db_snapshot = None
                    logging.warning("[BACKUP] VACUUM INTO failed; zipping live db file")
            except Exception as e:
                db_snapshot = None
                logging.warning("[BACKUP] db snapshot unavailable: %s" % e)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, names in os.walk(DATA_DIR):
                # prune excluded subdirs in-place
                dirs[:] = [d for d in dirs if d not in EXCLUDE_DIR_NAMES]
                for name in names:
                    if name.endswith(EXCLUDE_SUFFIXES):
                        continue
                    full = os.path.join(root, name)
                    arc = os.path.relpath(full, ".")
                    try:
                        if name.endswith(".session"):
                            # copy first (file is open by Telethon), then zip the copy
                            cp = os.path.join(sess_tmp, name)
                            shutil.copy2(full, cp)
                            zf.write(cp, arc)
                        elif name == "tabchi.db" and db_snapshot:
                            # zip the consistent VACUUM snapshot instead of the live file
                            zf.write(db_snapshot, arc)
                        elif name.startswith("tabchi.db-") and db_snapshot:
                            # WAL/-shm sidecars are folded into the snapshot — skip them
                            continue
                        else:
                            zf.write(full, arc)
                        files += 1
                    except Exception as e:
                        logging.warning("[BACKUP] skip %s: %s" % (arc, e))
        os.replace(tmp_path, dest)
        _write_meta(dest)
        _prune()
        return {"ok": True, "path": dest, "size_bytes": os.path.getsize(dest),
                "files": files, "stamp": stamp}
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        logging.error("[BACKUP] failed: %s" % e)
        return {"ok": False, "error": str(e)}
    finally:
        shutil.rmtree(sess_tmp, ignore_errors=True)


def _write_meta(path):
    try:
        meta = {"created": int(time.time()), "path": path,
                "size_bytes": os.path.getsize(path)}
        with open(BACKUP_META, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _prune():
    """Keep only the newest KEEP zips; delete the older ones and log each deletion."""
    try:
        zips = [os.path.join(BACKUP_DIR, f) for f in os.listdir(BACKUP_DIR)
                if f.startswith("db_backup_") and f.endswith(".zip")]
        zips.sort(key=os.path.getmtime, reverse=True)
        removed = 0
        for old in zips[KEEP:]:
            try:
                os.remove(old)
                removed += 1
                logging.info("[BACKUP] pruned old backup: %s" % os.path.basename(old))
            except Exception as e:
                logging.warning("[BACKUP] prune failed for %s: %s" % (old, e))
        if removed:
            logging.info("[BACKUP] prune done: %d removed, %d kept (cap %d)" % (removed, len(zips) - removed, KEEP))
    except Exception as e:
        logging.warning("[BACKUP] prune: %s" % e)


def latest():
    if not os.path.exists(BACKUP_META):
        return None
    try:
        with open(BACKUP_META, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def last_backup_text():
    m = latest()
    if not m:
        return "هنوز بکاپی ساخته نشده است."
    from datetime import datetime
    import pytz
    tehran = pytz.timezone("Asia/Tehran")
    dt = datetime.fromtimestamp(m["created"], tz=tehran)
    size = m.get("size_bytes", 0)
    if size > 1024 * 1024:
        sz = "%.1f MB" % (size / 1024 / 1024)
    elif size > 1024:
        sz = "%.0f KB" % (size / 1024)
    else:
        sz = "%d B" % size
    return "آخرین بکاپ: %s\nحجم: %s\nمسیر: %s" % (dt.strftime("%Y-%m-%d %H:%M"), sz, m.get("path"))


async def backup_and_report(bot):
    """Run a backup and post the ZIP FILE to the report group's backup topic.

    The user explicitly asked for the complete zip (sessions included) to be
    sent to the topic, so the file goes to Telegram. A status text is posted too
    so the admin sees time/size/path even if the file send fails.
    """
    import report
    res = make_backup()
    if not res.get("ok"):
        await report.send_report(bot, "backup",
                                 "❌ ساخت بکاپ ناموفق بود: %s" % res.get("error"))
        return False, res.get("error")
    size = res.get("size_bytes", 0)
    sz = ("%.1f MB" % (size / 1024 / 1024)) if size > 1024 * 1024 else ("%.0f KB" % (size / 1024))
    caption = ("🗄 بکاپ کامل دیتابیس\n"
               "📄 فایل‌ها: %d\n"
               "💾 حجم: %s\n"
               "🕐 %s" % (res.get("files"), sz, _tehran_stamp()))
    ok, msg = await report.send_report_file(bot, "backup", res["path"], caption)
    if ok:
        return True, "بکاپ کامل ساخته شد و فایل zip به تاپیک بکاپ فرستاده شد (%s)." % last_backup_text()
    # file send failed — post the status text so the admin knows the zip exists on the server
    await report.send_report(bot, "backup",
                             "🗄 بکاپ ساخته شد ولی ارسال فایل ناکام بود:\n%s\n%s"
                             % (last_backup_text(), msg))
    return True, "بکاپ ساخته شد (ارسال فایل: %s)" % msg


def _tehran_stamp():
    from datetime import datetime
    import pytz
    return datetime.now(pytz.timezone("Asia/Tehran")).strftime("%Y-%m-%d %H:%M")


def _fmt_size(n):
    n = float(n or 0)
    if n > 1024 * 1024:
        return "%.2f MB" % (n / 1024 / 1024)
    if n > 1024:
        return "%.0f KB" % (n / 1024)
    return "%d B" % n


def make_full_backup():
    """Run tabchi_backup.py (code + data + unit, one tar.gz). Blocking; call
    via run_in_executor from the bot. Returns dict: ok, path, size_bytes, files,
    sessions, error."""
    import re
    import subprocess
    import sys
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tabchi_backup.py")
    if not os.path.exists(script):
        return {"ok": False, "error": "tabchi_backup.py not found"}
    try:
        r = subprocess.run([sys.executable, script], capture_output=True, text=True,
                           timeout=300, cwd=os.path.dirname(script))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"^saved:\s*(.+)$", out, re.M)
    if r.returncode != 0 or not m:
        return {"ok": False, "error": out.strip()[-400:] or ("exit %s" % r.returncode)}
    path = m.group(1).strip()
    size = re.search(r"^size:\s*([\d.]+) MB\s+entries:\s*(\d+)", out, re.M)
    sess = re.search(r"sessions:\s*(\d+)", out)
    return {"ok": True, "path": path, "size_bytes": os.path.getsize(path),
            "files": int(size.group(2)) if size else 0,
            "sessions": int(sess.group(1)) if sess else 0}


async def full_backup_and_report(bot):
    """Full single-file backup (code + data) sent as a FILE to the backup topic.
    Mirrors backup_and_report() but for the complete archive."""
    import asyncio
    import report
    res = await asyncio.get_running_loop().run_in_executor(None, make_full_backup)
    if not res.get("ok"):
        await report.send_report(bot, "backup",
                                 "❌ ساخت بکاپ کامل ناموفق بود: %s" % res.get("error"))
        return False, res.get("error")
    name = os.path.basename(res["path"])
    caption = ("🗄 بکاپ کامل ربات (کد + دیتابیس)\n"
               "📄 فایل‌ها: %d\n"
               "🔑 سشن‌ها: %d\n"
               "💾 حجم: %s\n"
               "🕐 %s\n"
               " `%s`" % (res.get("files", 0), res.get("sessions", 0),
                           _fmt_size(res.get("size_bytes")), _tehran_stamp(), name))
    ok, msg = await report.send_report_file(bot, "backup", res["path"], caption)
    if ok:
        return True, "بکاپ کامل ساخته شد و فایل آن به تاپیک بکاپ فرستاده شد."
    await report.send_report(bot, "backup",
                             "🗄 بکاپ کامل ساخته شد ولی ارسال فایل ناکام بود:\n%s\n%s" % (name, msg))
    return True, "بکاپ کامل ساخته شد (%s) ولی ارسال فایل ناکام بود: %s" % (name, msg)


def list_full_backups(limit=10):
    """Newest-first list of full archives on this server. Returns [(path, size, mtime)]."""
    import time as _t
    seen, out = set(), []
    for d in ("backups/full", "backups", "/root"):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.startswith("tabchi_backup_") and f.endswith(".tar.gz"):
                p = os.path.abspath(os.path.join(d, f))
                if p in seen:
                    continue
                seen.add(p)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                out.append((p, st.st_size, st.st_mtime))
    out.sort(key=lambda x: x[2], reverse=True)
    return out[:limit]


def save_uploaded_backup(file_path, original_name):
    """Move a backup the admin sent in Telegram into backups/full/ with a safe name.
    Returns (ok, path_or_error)."""
    import re
    import shutil
    name = os.path.basename(original_name or "tabchi_backup_upload.tar.gz")
    if not name.startswith("tabchi_backup_"):
        name = "tabchi_backup_" + name
    if not name.endswith(".tar.gz"):
        return False, "فایل باید tabchi_backup_*.tar.gz باشد"
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    os.makedirs("backups/full", exist_ok=True)
    dest = os.path.join("backups", "full", name)
    if os.path.exists(dest):
        stem, ext = dest[:-len(".tar.gz")], ".tar.gz"
        i = 1
        while os.path.exists("%s_%d%s" % (stem, i, ext)):
            i += 1
        dest = "%s_%d%s" % (stem, i, ext)
    try:
        shutil.move(file_path, dest)
        os.chmod(dest, 0o600)
    except Exception as e:
        return False, str(e)
    return True, os.path.abspath(dest)


async def backup_job(context):
    """JobQueue entry: periodic DB backup (PTB passes the Job as `context`)."""
    try:
        await backup_and_report(context.bot)
    except Exception as e:
        logging.error("[BACKUP] job failed: %s" % e)
