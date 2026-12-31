# -*- coding: utf-8 -*-
"""
migrate_to_db.py — one-time JSON -> SQLite migration.

- Imports every existing JSON store into data/tabchi.db (idempotent:
  running twice keeps the NEWER of file/db? No — file wins only if db
  row missing; a --force flag overwrites db rows from files).
- Leaves the original files untouched (they become stale artifacts).
- Prints a table of what was imported so the operator can verify.

Run:  python3 migrate_to_db.py            (first import)
      python3 migrate_to_db.py --force    (re-import, files win)
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))

# (json file path relative to /root/tabchi_new, logical store name)
MIGRATIONS = [
    ("data/subscriptions.json",        db.S_SUBSCRIPTIONS),
    ("data/balances_tapchi.json",      db.S_BALANCES),
    ("data/tapchi_accounts.json",      db.S_ACCOUNTS),
    ("data/bot_users.json",            db.S_BOT_USERS),
    ("data/tickets.json",              db.S_TICKETS),
    ("data/clock_state.json",          db.S_CLOCK_STATE),
    ("read_clock_font_for_user.json",  db.S_CLOCK_FONT),
    ("data/auto_reply_status.json",    db.S_AUTO_REPLY),
    ("data/auto_reply_active_sessions.json", db.S_ACTIVE_SESSIONS),
    ("replied_users.json",             db.S_REPLIED_USERS),
    ("normal_monshi_messages.json",    db.S_NORMAL_MONSHI),
    ("tapchi_trials.json",             db.S_TRIALS),
    ("data/card_config.json",          db.S_CARD_CFG),
    ("data/card_requests.json",        db.S_CARD_REQ),
    ("data/forced_join.json",          db.S_FORCED_JOIN),
    ("data/report_config.json",        db.S_REPORT_CFG),
    ("data/shop.json",                 db.S_SHOP),
    ("data/ton_config.json",           db.S_TON_CFG),
    ("data/ton_deposits.json",         db.S_TON_DEPOSITS),
    ("data/ton_rates.json",            db.S_TON_RATES),
    ("data/ui_theme.json",             db.S_UI_THEME),
    ("data/ui_button_catalog.json",    db.S_UI_CATALOG),
    ("data/version.json",              db.S_VERSION),
    ("data/pending_payments.json",     db.S_PENDING_PAYMENTS),
    ("data/user_subscriptions.json",   db.S_USER_SUBSCRIPTIONS),
    ("api.json",                       db.S_API),
    ("known_users.json",               db.S_KNOWN_USERS),
]


def main():
    force = "--force" in sys.argv
    print(f"{'file':44s} {'store':34s} result")
    print("-" * 92)
    imported = missing = skipped = 0
    for path, store in MIGRATIONS:
        full = os.path.join(BASE, path)
        exists_in_db = db.load(store, None) is not None
        if not os.path.exists(full):
            if exists_in_db:
                print(f"{path:44s} {store:34s} (file absent, db row kept)")
                skipped += 1
            else:
                print(f"{path:44s} {store:34s} (absent -> empty dict seeded)")
                db.save(store, {})
                missing += 1
            continue
        if exists_in_db and not force:
            print(f"{path:44s} {store:34s} (db row exists, kept — use --force)")
            skipped += 1
            continue
        ok_store, ok = db.import_json_file(full, store)
        print(f"{path:44s} {store:34s} {'OK' if ok else 'FAILED'}")
        imported += 1 if ok else 0
    print("-" * 92)
    print(f"imported: {imported}, seeded-empty: {missing}, kept: {skipped}")
    print("db stats:", db.stats())


if __name__ == "__main__":
    main()
