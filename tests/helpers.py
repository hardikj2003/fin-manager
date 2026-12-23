import unittest
import uuid
from datetime import date

from finmgr import config, db

assert "finmgr-test-" in str(config.DB_PATH), "refusing to run tests against real data"
MONTH = date.today().strftime("%Y-%m")
DAY = f"{MONTH}-01"


class DBCase(unittest.TestCase):
    def setUp(self):
        for suffix in ("", "-wal", "-shm"):
            config.DB_PATH.with_name(config.DB_PATH.name + suffix).unlink(missing_ok=True)
        if config.BACKUP_DIR.exists():
            for f in config.BACKUP_DIR.iterdir():
                f.unlink()
        db.init_db()

    def account(self, conn, name):
        return conn.execute("SELECT id FROM accounts WHERE name=?", (name,)).fetchone()[0]

    def add(self, conn, amount, cp, category="Food & Dining", kind="expense", account="HSBC Savings",
            src="heuristic", channel="UPI", day=DAY):
        return conn.execute("""INSERT INTO transactions(account_id, date, amount, description, counterparty, channel,
                               category, kind, cat_source, hash) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                            (self.account(conn, account), day, amount, cp, cp, channel, category, kind, src,
                             uuid.uuid4().hex)).lastrowid

    def query(self, sql, *params):
        conn = db.connect()
        try:
            return db.rows(conn, sql, params)
        finally:
            conn.close()
