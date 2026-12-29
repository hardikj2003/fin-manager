import io
import json
from unittest import mock

from fastapi.testclient import TestClient

from .helpers import MONTH, DBCase
from finmgr import api, backup, config, db, importers
from finmgr.importers import preview, undo
from finmgr.importers.base import NeedsPassword, ParsedStatement, RawTxn, check_balances

HEAD = "Date,Narration,Debit,Credit,Balance\n"
D = lambda n: f"{n:02d}/{MONTH[5:]}/{MONTH[:4]}"  # noqa: E731
ZEPTO = f"{D(1)},UPI/ZEPTO/666017197959/pay,245.00,,755.00\n"
SWIGGY = f"{D(1)},UPI/SWIGGY/666017197960/pay,55.00,,700.00\n"
RAHUL = f"{D(1)},UPI/RAHUL SHARMA/666017197961/pay,100.00,,600.00\n"
STATE = ["transactions", "accounts", "people", "holdings", "stock_trades", "inv_transactions", "splits", "recurring",
         "alerts", "import_seen", "import_undo", "merged_manual", "imports"]


class ImportCase(DBCase):
    def setUp(self):
        super().setUp()
        preview.clear()
        self.c = TestClient(api.app, base_url="http://127.0.0.1:8765")

    def dump(self, *tables):
        return {t: self.query(f"SELECT * FROM {t}") for t in tables or STATE}

    def add_file(self, text, name="hsbc.csv"):
        r = self.c.post("/api/imports/preview", files=[("files", (name, io.BytesIO(text.encode())))])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["tokens"][0]

    def view(self, token):
        return next(i for i in self.c.get("/api/imports/preview").json()["items"] if i["token"] == token)

    def confirm(self, token, skip=()):
        return self.c.post(f"/api/imports/preview/{token}/confirm", json={"skip": list(skip)}).json()

    def load(self, text, name="hsbc.csv"):
        r = self.confirm(self.add_file(text, name))
        self.assertEqual(r["status"], "ok", r)
        return r["import_id"]

    def undo(self, import_id):
        r = self.c.post(f"/api/imports/{import_id}/undo")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def payees(self):
        return sorted(r["counterparty"] for r in self.query("SELECT counterparty FROM transactions"))


class Preview(ImportCase):
    def test_preview_saves_nothing(self):
        before = self.dump()
        v = self.view(self.add_file(HEAD + ZEPTO + SWIGGY + RAHUL))
        self.assertEqual((v["account"]["name"], len(v["rows"]), v["closing_balance"]), ("HSBC Savings", 3, 600))
        self.assertEqual(v["balance_check"], {"checked": 2, "mismatches": 0})
        self.assertEqual(v["rows"][0]["category"], "Groceries")
        self.assertEqual(self.dump(), before)

    def test_new_account_in_preview_is_not_created(self):
        v = self.view(self.add_file(HEAD + ZEPTO, "axis bank.csv"))
        self.assertTrue(v["account_is_new"])
        self.assertEqual(len(self.query("SELECT * FROM accounts")), 5)

    def test_confirm_imports_and_skips_unticked(self):
        t = self.add_file(HEAD + ZEPTO + SWIGGY + RAHUL)
        r = self.confirm(t, skip=[1])
        self.assertEqual((r["status"], r["added"]), ("ok", 2))
        self.assertEqual(self.payees(), ["RAHUL SHARMA", "ZEPTO"])
        self.assertFalse((config.STAGING_DIR / t).exists())
        self.assertEqual(self.c.post(f"/api/imports/preview/{t}/confirm", json={}).status_code, 404)

    def test_duplicates_are_marked_and_open_previews_update(self):
        a, b = self.add_file(HEAD + ZEPTO + SWIGGY), self.add_file(HEAD + SWIGGY + RAHUL)
        self.assertEqual([r["status"] for r in self.view(b)["rows"]], ["new", "new"])
        self.confirm(a)
        self.assertEqual([r["status"] for r in self.view(b)["rows"]], ["duplicate", "new"])

    def test_same_file_again(self):
        self.load(HEAD + ZEPTO)
        self.assertEqual(self.view(self.add_file(HEAD + ZEPTO))["status"], "duplicate_file")

    def test_change_account_is_remembered(self):
        kotak = self.query("SELECT id FROM accounts WHERE name='Kotak Savings'")[0]["id"]
        text = "Account 1234567890\n" + HEAD + ZEPTO
        t = self.add_file(text)
        self.assertEqual(self.c.patch(f"/api/imports/preview/{t}", json={"account_id": 999}).status_code, 404)
        self.c.patch(f"/api/imports/preview/{t}", json={"account_id": kotak})
        self.assertEqual(self.view(t)["account"]["name"], "Kotak Savings")
        imp = self.confirm(t)["import_id"]
        self.assertEqual(self.view(self.add_file(text + SWIGGY))["account"]["name"], "Kotak Savings")
        self.undo(imp)
        self.assertEqual(self.query("SELECT id FROM accounts WHERE number_hint IS NOT NULL"), [])

    def test_balance_check(self):
        rows = [RawTxn("2026-01-01", "a", -10, 90), RawTxn("2026-01-02", "b", -20, 70), RawTxn("2026-01-03", "c", 5, 75)]
        st = lambda t: ParsedStatement("x", "savings", "t", t)  # noqa: E731
        self.assertEqual(check_balances(st(rows))["mismatches"], [])
        self.assertEqual(check_balances(st(rows[::-1]))["mismatches"], [])
        rows[1].amount = -21
        self.assertEqual(check_balances(st(rows))["mismatches"], [1])
        self.assertEqual(check_balances(st(rows[::-1]))["mismatches"], [1])
        self.assertIsNone(check_balances(st([RawTxn("2026-01-01", "a", -10)])))

    def test_unreadable_file_and_discard(self):
        t = self.add_file("hello", "notes.txt")
        self.assertEqual(self.view(t)["status"], "failed")
        self.c.delete(f"/api/imports/preview/{t}")
        self.assertEqual(self.c.get("/api/imports/preview").json()["items"], [])
        self.assertFalse((config.STAGING_DIR / t).exists())

    def test_password_prompt(self):
        st = ParsedStatement("hsbc", "savings", "t", [RawTxn(f"{MONTH}-01", "UPI/ZEPTO/666017197959", -10)])

        def parse(data, name, password, llm):
            if password != "right":
                raise NeedsPassword("locked")
            return "statement", st
        with mock.patch.object(importers, "parse_file", parse):
            t = self.add_file("x", "a.pdf")
            self.assertEqual(self.view(t)["status"], "needs_password")
            self.c.patch(f"/api/imports/preview/{t}", json={"password": "wrong"})
            self.assertIn("didn't work", self.view(t)["error"])
            self.c.patch(f"/api/imports/preview/{t}", json={"password": "right"})
            self.assertNotIn("right", json.dumps(self.view(t)))
            self.assertEqual(self.confirm(t)["added"], 1)

    def test_file_names_stay_inside_staging(self):
        for name in ("../../evil.csv", "..", "/etc/x.csv", "a\\b.csv", ".hidden"):
            token = preview.add(name, io.BytesIO(b"x"))
            self.assertEqual(preview._items[token].path.resolve().parent, (config.STAGING_DIR / token).resolve())

    def test_failed_import_keeps_no_rows(self):
        t = self.add_file(HEAD + ZEPTO)
        with mock.patch.object(importers, "post_process", side_effect=RuntimeError("boom")):
            self.assertEqual(self.confirm(t)["status"], "failed")
        self.assertEqual(self.payees(), [])
        self.assertEqual([i["status"] for i in self.query("SELECT status FROM imports")], ["failed"])


class Undo(ImportCase):
    def test_everything_goes_back(self):
        before = self.dump(*[t for t in STATE if t != "imports"])
        i = self.load(HEAD + ZEPTO + SWIGGY + RAHUL + f"{D(1)},BIG SHOP,20000.00,,-19400.00\n", "axis bank.csv")
        self.assertTrue(self.query("SELECT * FROM alerts"))
        self.assertEqual(self.undo(i)["removed"], 4)
        self.assertEqual(self.dump(*before), before)
        self.assertEqual([b["kind"] for b in backup.list_backups()], ["before-undo"])
        self.assertEqual(self.c.post(f"/api/imports/{i}/undo").status_code, 400)  # only once
        self.assertEqual(self.query("SELECT net_worth FROM networth_snapshots WHERE net_worth != 0"), [])
        self.load(HEAD + ZEPTO + SWIGGY + RAHUL)  # and it can be imported again

    def test_overlapping_statement_keeps_shared_rows(self):
        a = self.load(HEAD + ZEPTO + SWIGGY)
        b = self.load(HEAD + SWIGGY + RAHUL)
        s = self.c.get(f"/api/imports/{a}/undo").json()
        self.assertEqual((s["removed"], s["kept"]), (1, 1))
        self.undo(a)
        self.assertEqual(self.payees(), ["RAHUL SHARMA", "SWIGGY"])
        self.undo(b)
        self.assertEqual(self.payees(), [])

    def test_logged_entry_and_split_come_back(self):
        aid = self.query("SELECT id FROM accounts WHERE name='HSBC Savings'")[0]["id"]
        self.c.post("/api/transactions", json={"date": f"{MONTH}-01", "account_id": aid, "amount": 245,
                                               "description": "veggies", "category": "Groceries", "notes": "for party"})
        with db.tx() as c:
            c.execute("INSERT INTO people(name, relation) VALUES ('AMIT', 'friend')")
            c.execute("INSERT INTO splits(txn_id, person_id, share) SELECT t.id, p.id, 100 FROM transactions t, people p")
        before = self.dump("transactions", "splits")
        t = self.add_file(HEAD + ZEPTO)
        self.assertEqual(self.view(t)["rows"][0]["status"], "merged")
        self.assertEqual(self.dump("transactions", "splits"), before)
        r = self.undo(self.confirm(t)["import_id"])
        self.assertEqual((r["removed"], r["restored"], r["edited"]), (1, 1, 0))
        after = self.dump("transactions", "splits")
        for d in (before, after):  # ids may differ, contents may not
            for x in d["transactions"] + d["splits"]:
                x.pop("id"), x.pop("txn_id", None)
        self.assertEqual(after, before)

    def test_edits_are_counted(self):
        i = self.load(HEAD + ZEPTO + SWIGGY)
        tid = self.query("SELECT id FROM transactions ORDER BY id")[0]["id"]
        self.c.patch(f"/api/transactions/{tid}", json={"notes": "hi"})
        self.assertEqual(self.c.get(f"/api/imports/{i}/undo").json()["edited"], 1)

    def test_other_half_of_a_transfer_is_released(self):
        a = self.load(HEAD + f"{D(1)},CREDIT CARD PAYMENT,500.00,,500.00\n")
        with db.tx() as c:
            self.add(c, 500, "PAYMENT RECEIVED", "Credit Card Payment", "cc_payment", account="Kotak Credit Card")
            importers.post_process(c)
        self.assertEqual(len(self.query("SELECT 1 FROM transactions WHERE transfer_id IS NOT NULL")), 2)
        self.undo(a)
        self.assertEqual(self.query("SELECT transfer_id, kind FROM transactions"), [{"transfer_id": None, "kind": "cc_payment"}])

    def test_undone_balance_no_longer_counts(self):
        a = self.load(HEAD + ZEPTO)
        bal = lambda: next(x["balance"] for x in self.c.get("/api/accounts").json() if x["name"] == "HSBC Savings")  # noqa: E731
        self.assertEqual(bal(), 755)
        self.undo(a)
        self.assertIsNone(bal())

    def test_inbox_imports_can_be_undone(self):
        (config.INBOX_DIR / "hsbc.csv").write_text(HEAD + ZEPTO)
        with mock.patch("finmgr.watcher._notify"):
            r = self.c.post("/api/imports/scan").json()["results"][0]
        self.undo(r["import_id"])
        self.assertEqual(self.payees(), [])

    def test_old_imports_say_why(self):
        i = self.load(HEAD + ZEPTO)
        with db.tx() as c:
            c.execute("DELETE FROM import_undo")
        r = self.c.post(f"/api/imports/{i}/undo")
        self.assertEqual((r.status_code, backup.list_backups()), (400, []))
        self.assertIn("before undo existed", r.json()["detail"])
        self.assertFalse(self.c.get("/api/imports").json()["history"][0]["can_undo"])


class Investments(ImportCase):
    HOLD = "Symbol,Qty,Avg. price,LTP\n"
    TRADES = "symbol,trade_date,trade_type,quantity,price\n"

    def test_holdings_go_back_newest_first(self):
        t = self.add_file(self.HOLD + "INFY,10,100,120\n", "h.csv")
        self.assertEqual((self.view(t)["kind"], self.view(t)["added"]), ("investment", 1))
        self.assertEqual(self.query("SELECT * FROM holdings"), [])
        a = self.confirm(t)["import_id"]
        before = self.dump("holdings")
        b = self.load(self.HOLD + "INFY,12,100,130\nTCS,1,10,20\n", "h2.csv")
        self.c.post("/api/holdings", json={"asset_type": "gold", "name": "Ring", "value": 5})
        r = self.c.post(f"/api/imports/{a}/undo")
        self.assertEqual(r.status_code, 400)
        self.assertIn("h2.csv", r.json()["detail"])
        self.undo(b)
        self.assertEqual([h for h in self.dump("holdings")["holdings"] if h["source"] != "manual"], before["holdings"])
        self.undo(a)
        self.assertEqual([h["name"] for h in self.query("SELECT name FROM holdings")], ["Ring"])

    def test_tradebook(self):
        self.load(self.TRADES + "INFY,2026-01-05,buy,10,100\n", "t1.csv")
        before = self.dump("holdings", "stock_trades")
        b = self.load(self.TRADES + "INFY,2026-02-05,sell,4,150\n", "t2.csv")
        self.undo(b)
        after = self.dump("holdings", "stock_trades")
        self.assertEqual(after, before)

    def test_cas_file_is_only_written_on_import(self):
        f = undo.MF_CAS_FILE
        f.write_text("old")
        self.addCleanup(lambda: f.unlink(missing_ok=True))

        def fake(conn, data, password):
            conn.execute("INSERT INTO holdings(source, asset_type, name, value) VALUES ('cas_mf','mf','Fund',1)")
            return {"added": 1, "kind": "mf_cas", "period_end": "2026-12-01", "mf_cas_json": "new"}
        from finmgr.importers import cas
        with mock.patch.object(importers, "parse_file", lambda *a: ("investment", ("cas", b""))), \
                mock.patch.object(cas, "import_cas", fake):
            t = self.add_file("x", "cas.pdf")
            self.view(t)
            self.assertEqual(f.read_text(), "old")
            r = self.confirm(t)
            self.assertEqual(f.read_text(), "new")
            self.assertNotIn("mf_cas_json", r)
            self.undo(r["import_id"])
        self.assertEqual((f.read_text(), self.query("SELECT * FROM holdings")), ("old", []))
