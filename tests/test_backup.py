import stat

from .helpers import DBCase
from finmgr import backup, config, db


class Backups(DBCase):
    def names(self):
        return [r["counterparty"] for r in self.query("SELECT counterparty FROM transactions ORDER BY id")]

    def test_empty_database_is_not_backed_up(self):
        self.assertIsNone(backup.ensure_daily())
        self.assertEqual(backup.list_backups(), [])

    def test_backup_and_restore(self):
        with db.tx() as c:
            self.add(c, -10, "FIRST")
        b = backup.ensure_daily()
        self.assertIsNone(backup.ensure_daily())  # once a day
        self.assertEqual(stat.S_IMODE((config.BACKUP_DIR / b["name"]).stat().st_mode), 0o600)
        with db.tx() as c:
            self.add(c, -20, "SECOND")
        r = backup.restore(b["name"])
        self.assertEqual(self.names(), ["FIRST"])
        backup.restore(r["safety_backup"])  # and back again
        self.assertEqual(self.names(), ["FIRST", "SECOND"])

    def test_restore_after_data_was_wiped(self):
        with db.tx() as c:
            self.add(c, -10, "FIRST")
        b = backup.create("manual")
        with db.tx() as c:
            c.execute("DELETE FROM transactions")
        self.assertIsNone(backup.restore(b["name"])["safety_backup"])
        self.assertEqual(self.names(), ["FIRST"])

    def test_bad_backups_leave_data_alone(self):
        with db.tx() as c:
            self.add(c, -10, "FIRST")
        backup.create("manual")
        bad = "fin-2020-01-01-000000-manual.db"
        (config.BACKUP_DIR / bad).write_bytes(b"not a database" * 100)
        for name in (bad, "../finance.db", "fin-2020-01-02-000000-manual.db"):
            with self.assertRaises(backup.BackupError):
                backup.restore(name)
        self.assertEqual(self.names(), ["FIRST"])

    def test_pruning(self):
        config.BACKUP_DIR.mkdir(exist_ok=True)
        for m in ("01", "02", "03"):
            for d in range(1, 29):
                (config.BACKUP_DIR / f"fin-2026-{m}-{d:02d}-090000-daily.db").touch()
        (config.BACKUP_DIR / "fin-2020-01-01-090000-manual.db").touch()
        backup._prune()
        left = [b["name"][4:14] for b in backup.list_backups() if b["kind"] == "daily"]
        self.assertEqual(len(left), 31)
        self.assertEqual(left[-1], "2026-01-28")  # newest of the old month survives
        self.assertTrue(any(b["kind"] == "manual" for b in backup.list_backups()))


class Upgrade(DBCase):
    def test_old_database_is_backed_up_then_fixed_once(self):
        with db.tx() as c:
            self.add(c, -5000, "ATM", "Cash Withdrawal", "expense")
            self.add(c, -9000, "INSURER", "Health Insurance", "expense")
            c.execute("UPDATE categories SET grp='Lifestyle', kind='expense' WHERE name='Cash Withdrawal'")
            c.execute("UPDATE rules SET kind='expense' WHERE category='Cash Withdrawal'")
            c.execute("PRAGMA user_version = 0")
        db.init_db()
        db.init_db()
        self.assertEqual([b["kind"] for b in backup.list_backups()], ["before-upgrade"])
        t = self.query("SELECT kind, tax_tag FROM transactions ORDER BY id")
        self.assertEqual(t, [{"kind": "transfer", "tax_tag": None}, {"kind": "expense", "tax_tag": "80D"}])
        self.assertEqual(self.query("SELECT DISTINCT kind FROM rules WHERE category='Cash Withdrawal'"), [{"kind": "transfer"}])
