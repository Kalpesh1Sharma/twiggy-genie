"""Bounded retention. Run as python -m genie.maintenance on an initialized database."""

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .config import settings


def initialize(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS allowances(day INTEGER,bucket TEXT,n INTEGER NOT NULL,PRIMARY KEY(day,bucket))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS activity(u INTEGER PRIMARY KEY REFERENCES users,seen REAL NOT NULL)"
    )
    c.execute("CREATE INDEX IF NOT EXISTS activity_seen ON activity(seen)")
    c.execute("CREATE INDEX IF NOT EXISTS session_user ON sessions(u,expires)")
    for table in ("sessions", "invites", "approvals"):
        c.execute(f"CREATE INDEX IF NOT EXISTS {table}_expiry ON {table}(expires)")
    c.execute(
        "INSERT OR IGNORE INTO activity SELECT id,? FROM users WHERE email IS NULL",
        (time.time(),),
    )


def clean(c, cfg=settings, now=None, apply=False):
    """Caller holds a single IMMEDIATE transaction or a read snapshot."""
    now = time.time() if now is None else now
    batch = cfg.cleanup_batch
    result = {}
    deferred = []
    for table in ("sessions", "approvals", "invites", "conversations", "allowances"):
        pred = "day<?" if table == "allowances" else "expires<=?"
        cutoff = int(now // 86400) - 1 if table == "allowances" else now
        rows = c.execute(
            f"SELECT rowid FROM {table} WHERE {pred} LIMIT ?", (cutoff, batch)
        ).fetchall()
        result[table] = len(rows)
        deferred.append((table, rows))
    # A guest with any dependent authorization state is deferred until its own expiry sweep.
    ids = c.execute(
        """WITH candidates AS (SELECT u,seen FROM activity WHERE seen<? ORDER BY seen LIMIT ?)
        SELECT id FROM candidates JOIN users ON id=candidates.u
        WHERE email IS NULL AND password IS NULL AND cart='{}'
        AND NOT EXISTS(SELECT 1 FROM sessions WHERE u=id)
        AND NOT EXISTS(SELECT 1 FROM conversations WHERE u=id)
        AND NOT EXISTS(SELECT 1 FROM approvals WHERE u=id)
        AND NOT EXISTS(SELECT 1 FROM invites WHERE u=id)
        AND NOT EXISTS(SELECT 1 FROM orders WHERE u=users.id AND cancelled=0 AND created>?)
        ORDER BY seen LIMIT ?""",
        (now - cfg.guest_days * 86400, batch, now - 60, batch),
    ).fetchall()
    result["guests"] = len(ids)
    if apply:
        for table, rows in deferred:
            c.executemany(f"DELETE FROM {table} WHERE rowid=?", rows)
        # Move protected guests behind the other candidates for a later sweep.
        c.execute(
            "UPDATE activity SET seen=? WHERE u IN (SELECT u FROM activity WHERE seen<? ORDER BY seen LIMIT ?)",
            (now, now - cfg.guest_days * 86400, batch),
        )
        for table in (
            "orders",
            "food_preferences",
            "display_names",
            "cart_limits",
            "activity",
        ):
            c.executemany(f"DELETE FROM {table} WHERE u=?", ids)
        c.executemany(
            "DELETE FROM users WHERE id=? AND email IS NULL AND password IS NULL AND cart='{}'",
            ids,
        )
    return result


def backup(source, target):
    with target.open("xb"):
        pass
    with closing(sqlite3.connect(target)) as dest:
        source.backup(dest)
        if (
            dest.execute("pragma integrity_check").fetchone()[0] != "ok"
            or dest.execute("pragma foreign_key_check").fetchone()
        ):
            raise ValueError("Backup verification failed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true")
    group.add_argument("--backup", type=Path)
    args = parser.parse_args()
    uri = args.database.resolve(strict=True).as_uri() + (
        "?mode=rw" if args.apply else "?mode=ro"
    )
    with closing(sqlite3.connect(uri, uri=True)) as c, c:
        c.execute("pragma foreign_keys=on")
        if args.backup:
            backup(c, args.backup)
            print("Backup verified")
        else:
            c.execute("begin immediate" if args.apply else "begin")
            print(
                json.dumps(dict(applied=args.apply, counts=clean(c, apply=args.apply)))
            )


if __name__ == "__main__":
    main()
