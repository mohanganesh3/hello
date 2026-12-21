"""Charges, kept in SQLite."""

import secrets
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS charges (
    id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    currency TEXT NOT NULL,
    client TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS charges_by_account ON charges (account, created_at);
CREATE INDEX IF NOT EXISTS charges_by_time ON charges (created_at);
"""

FIELDS = "id, account, amount_minor, currency, created_at"


def utc_now():
    """The time now, in UTC, to the millisecond, as the logs and the API give times."""
    now = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1000):03d}Z"


class Store:
    def __init__(self, path):
        self.path = path
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        finally:
            db.close()

    def _run(self, sql, args=()):
        # One connection a call: each request is handled in a thread of its own.
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            rows = db.execute(sql, args).fetchall()
            db.commit()
            return rows
        finally:
            db.close()

    def add(self, account, amount_minor, currency, client):
        charge = {
            "id": "ch_" + secrets.token_hex(8),
            "account": account,
            "amount_minor": amount_minor,
            "currency": currency,
            "created_at": utc_now(),
        }
        self._run(
            "INSERT INTO charges (id, account, amount_minor, currency, client, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (charge["id"], account, amount_minor, currency, client, charge["created_at"]),
        )
        return charge

    def get(self, charge_id):
        rows = self._run(f"SELECT {FIELDS} FROM charges WHERE id = ?", (charge_id,))
        return dict(rows[0]) if rows else None

    def list(self, account, limit):
        rows = self._run(
            f"SELECT {FIELDS} FROM charges WHERE account = ? ORDER BY created_at DESC LIMIT ?",
            (account, limit),
        )
        return [dict(row) for row in rows]

    def totals_between(self, start, end):
        return self._run(
            "SELECT currency, COUNT(*) AS count, SUM(amount_minor) AS total FROM charges"
            " WHERE created_at >= ? AND created_at < ? GROUP BY currency ORDER BY currency",
            (start, end),
        )
