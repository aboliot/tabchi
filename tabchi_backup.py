#!/usr/bin/env python3
"""Tabchi backup builder — mirza-style, TWO separate archives.

    python3 tabchi_backup.py [--out DIR] [--only code|db] [--full]

Produces, in DIR (default backups/full):
    tabchi_code_<version>_<YYYYmmdd_HHMMSS>.tar.gz   CODE only (what `tabchi install` needs)
        tabchi/   all .py modules + root state files (the bot token IS in Tapchi.py — the
                  code archive is still a secret)
        etc/      systemd unit + logrotate
        tabchi_cli, restore.sh, MANIFEST.txt
    tabchi_db_<YYYYmmdd_HHMMSS>.tar.gz               DATA only (what `tabchi import` needs)
        data/     whole tree with a VACUUM-INTO snapshot of tabchi.db and safe copies of the
                  .session files (these are the accounts' login keys — a secret)
        MANIFEST.txt

Safe while the bot is live: the live DB is never zipped in place and no live file is modified.
Both archives are secrets (bot token / account sessions): send them only to the backup topic.
"""
import argparse
import hashlib
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time

SRC = os.path.realpath(os.environ.get("TABCHI_HOME") or os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(SRC, "data")


def _excluded_root(name):
    if name in {"data", "backups", "__pycache__", "python-bot"}:
        return True
    if name.startswith("."):
        return True
    if name.endswith((".pyc", ".pyo", ".log", ".part", ".zip", ".tar.gz", ".old")):
        return True
    if name.startswith("bot.log"):
        return True
    if ".bak" in name or ".pre-" in name or name.startswith("tabchi_backup_") or name.startswith("tabchi_code_") or name.startswith("tabchi_db_"):
        return True
    return False


def _sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _snapshot_db(dest):
    """Consistent copy of data/tabchi.db via VACUUM INTO (includes the WAL)."""
    live = os.path.join(DATA, "tabchi.db")
    if not os.path.exists(live):
        return False, "no tabchi.db"
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % live, uri=True, timeout=30)
        try:
            conn.execute("VACUUM INTO ?", (dest,))
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    return os.path.exists(dest) and os.path.getsize(dest) > 0, "ok"


def _safe_copy_sqlite(src, dest):
    """Copy a .session (SQLite held open by Telethon) without tearing it."""
    try:
        s = sqlite3.connect("file:%s?mode=ro" % src, uri=True, timeout=15)
        try:
            d = sqlite3.connect(dest)
            try:
                s.backup(d)
            finally:
                d.close()
        finally:
            s.close()
        return "backup-api"
    except Exception:  # noqa: BLE001
        shutil.copy2(src, dest)
        return "copy2"


def bot_version():
    try:
        import re
        with open(os.path.join(SRC, "Tapchi.py"), encoding="utf-8", errors="replace") as f:
            m = re.search(r'^BOT_VERSION\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
            if m:
                return m.group(1)
    except Exception:
        pass
    return "0.0.0"


def _tar(top_items, stage, archive):
    with tarfile.open(archive, "w:gz", compresslevel=6) as tf:
        for top in top_items:
            p = os.path.join(stage, top)
            if os.path.exists(p):
                tf.add(p, arcname=top)
        return len(tf.getmembers())


def build_code(out_dir, stamp=None):
    """CODE archive. Returns (path, entries, notes)."""
    stamp = stamp or time.strftime("%Y%m%d_%H%M%S", time.localtime())
    ver = bot_version()
    os.makedirs(out_dir, exist_ok=True)
    archive = os.path.join(out_dir, "tabchi_code_%s_%s.tar.gz" % (ver, stamp))
    stage = tempfile.mkdtemp(prefix="tabchi_code_")
    notes = []
    try:
        code_dir = os.path.join(stage, "tabchi"); os.makedirs(code_dir)
        etc_dir = os.path.join(stage, "etc"); os.makedirs(etc_dir)
        n_code = 0
        for name in sorted(os.listdir(SRC)):
            full = os.path.join(SRC, name)
            if _excluded_root(name) or os.path.isdir(full) or os.path.islink(full):
                continue
            shutil.copy2(full, os.path.join(code_dir, name))
            n_code += 1
        # management tooling: copy in tabchi/ and at the archive root
        cli = os.path.join(SRC, "tabchi_cli")
        if not os.path.exists(cli):
            cli = "/usr/local/bin/tabchi"
        if os.path.exists(cli):
            shutil.copy2(cli, os.path.join(code_dir, "tabchi_cli"))
            shutil.copy2(cli, os.path.join(stage, "tabchi_cli"))
            os.chmod(os.path.join(stage, "tabchi_cli"), 0o755)
            if not os.path.exists(os.path.join(code_dir, "tabchi_cli")):
                notes.append("cli: from /usr/local/bin")
        rs = os.path.join(SRC, "tabchi_restore.sh")
        if os.path.exists(rs):
            shutil.copy2(rs, os.path.join(code_dir, "tabchi_restore.sh"))
            shutil.copy2(rs, os.path.join(stage, "restore.sh"))
            os.chmod(os.path.join(stage, "restore.sh"), 0o755)
        unit = "/etc/systemd/system/tabchi-new.service"
        if os.path.exists(unit):
            shutil.copy2(unit, os.path.join(etc_dir, "tabchi-new.service"))
        if os.path.exists("/etc/logrotate.d/tabchi-new"):
            shutil.copy2("/etc/logrotate.d/tabchi-new", os.path.join(etc_dir, "logrotate-tabchi-new"))
        with open(os.path.join(stage, "MANIFEST.txt"), "w", encoding="utf-8") as f:
            f.write("Tabchi CODE archive\nkind: code\nversion: %s\ncreated: %s (server local time)\nhost: %s\ncode files: %d\n"
                    % (ver, stamp, os.uname().nodename, n_code))
            f.write("Install on a new server:  bash restore.sh %s  (or: tabchi install %s)\n" % (os.path.basename(archive), os.path.basename(archive)))
        n = _tar(("tabchi", "etc", "restore.sh", "tabchi_cli", "MANIFEST.txt"), stage, archive)
        notes.append("code files: %d (version %s)" % (n_code, ver))
        return archive, n, notes
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def build_db(out_dir, stamp=None):
    """DATA archive. Returns (path, entries, notes)."""
    stamp = stamp or time.strftime("%Y%m%d_%H%M%S", time.localtime())
    if not os.path.isdir(DATA):
        sys.exit("data/ not found next to this script: %s" % DATA)
    os.makedirs(out_dir, exist_ok=True)
    archive = os.path.join(out_dir, "tabchi_db_%s.tar.gz" % stamp)
    stage = tempfile.mkdtemp(prefix="tabchi_db_")
    notes = []
    try:
        data_dir = os.path.join(stage, "data"); os.makedirs(data_dir)
        n_data = n_sessions = 0
        for root, dirs, files in os.walk(DATA):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            rel_root = os.path.relpath(root, DATA)
            target_root = data_dir if rel_root == "." else os.path.join(data_dir, rel_root)
            os.makedirs(target_root, exist_ok=True)
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, DATA)
                if rel in ("tabchi.db", "tabchi.db-wal", "tabchi.db-shm"):
                    continue
                if name.endswith((".tmp", ".pyc", ".part")):
                    continue
                dst = os.path.join(target_root, name)
                if name.endswith(".session"):
                    mode = _safe_copy_sqlite(full, dst)
                    n_sessions += 1
                    if mode != "backup-api":
                        notes.append("session %s copied with copy2" % rel)
                else:
                    shutil.copy2(full, dst)
                n_data += 1
        ok, msg = _snapshot_db(os.path.join(data_dir, "tabchi.db"))
        if not ok:
            sys.exit("FATAL: could not snapshot tabchi.db (%s)" % msg)
        notes.append("tabchi.db snapshot: %d bytes" % os.path.getsize(os.path.join(data_dir, "tabchi.db")))
        with open(os.path.join(stage, "MANIFEST.txt"), "w", encoding="utf-8") as f:
            f.write("Tabchi DB archive\nkind: db\ncreated: %s (server local time)\nhost: %s\ndata files: %d (sessions: %d)\n"
                    % (stamp, os.uname().nodename, n_data, n_sessions))
            f.write("tabchi.db snapshot sha256: %s\n" % _sha256(os.path.join(data_dir, "tabchi.db")))
            f.write("Restore: tabchi import %s  (or the admin panel: 📥 ریستور بکاپ)\n" % os.path.basename(archive))
        n = _tar(("data", "MANIFEST.txt"), stage, archive)
        return archive, n, notes
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(SRC, "backups", "full"))
    ap.add_argument("--only", choices=["code", "db"], default=None)
    a = ap.parse_args()
    results = []
    if a.only != "db":
        p, n, notes = build_code(a.out)
        results.append(p)
        print("saved_code: %s" % p)
        print("size_code: %.2f MB   entries: %d" % (os.path.getsize(p) / 1048576.0, n))
        for line in notes:
            print("note:", line)
    if a.only != "code":
        p, n, notes = build_db(a.out)
        results.append(p)
        print("saved_db: %s" % p)
        print("size_db: %.2f MB   entries: %d" % (os.path.getsize(p) / 1048576.0, n))
        for line in notes:
            print("note:", line)
    for p in results:
        print("sha256: %s  %s" % (_sha256(p), os.path.basename(p)))
    print("The archives contain the bot token and the account sessions: keep them private.")


if __name__ == "__main__":
    main()
