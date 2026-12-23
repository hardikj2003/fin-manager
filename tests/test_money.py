from .helpers import DAY, MONTH, DBCase
from finmgr import alerts, analytics, api, categorize, db, networth, tax
from finmgr.importers import store_statement
from finmgr.importers.base import ParsedStatement, RawTxn


class Splits(DBCase):
    def test_every_view_uses_your_share(self):
        with db.tx() as c:
            t = self.add(c, -3000, "DINNER")
            p = categorize.ensure_person(c, "RAHUL SHARMA")
            c.execute("INSERT INTO budgets VALUES ('Food & Dining', 2000)")
            alerts.generate(c)
            self.assertEqual(len(db.rows(c, "SELECT * FROM alerts WHERE type='budget'")), 1)
        api.set_splits(t, [api.SplitIn(person_id=p["id"], share=2000)])
        with db.tx() as c:
            self.assertEqual(analytics.month_totals(c, MONTH)["spending"], 1000)
            self.assertEqual(tax.fy_summaries(c)[0]["spending"], 1000)
            self.assertEqual(db.rows(c, "SELECT * FROM alerts WHERE type='budget'"), [])  # stale alert removed

    def test_dismissed_alert_stays_dismissed(self):
        with db.tx() as c:
            self.add(c, -3000, "DINNER")
            c.execute("INSERT INTO budgets VALUES ('Food & Dining', 2000)")
            alerts.generate(c)
            c.execute("UPDATE alerts SET dismissed=1")
            alerts.generate(c)
            self.assertEqual(db.rows(c, "SELECT * FROM alerts WHERE dismissed=0"), [])


class Cash(DBCase):
    def cash(self, c):
        return next(a["balance"] for a in networth.balances(c) if a["type"] == "cash")

    def test_withdrawal_is_not_spending(self):
        with db.tx() as c:
            ctx = categorize.Context(c)
            r = categorize.classify(ctx, {"amount": -5000, "description": "ATM WDL", "counterparty": "ATM",
                                          "channel": "ATM", "account_type": "savings"})
            self.assertEqual((r["category"], r["kind"]), ("Cash Withdrawal", "transfer"))
            self.assertIsNone(self.cash(c))
            self.add(c, -5000, "ATM", r["category"], r["kind"], channel="ATM")
            self.add(c, -1200, "VEGETABLES", "Groceries", account="Cash", channel="MANUAL")
            self.assertEqual(analytics.month_totals(c, MONTH)["spending"], 1200)
            self.assertEqual(self.cash(c), 3800)

    def test_setting_cash_balance_records_the_gap(self):
        with db.tx() as c:
            self.add(c, -5000, "ATM", "Cash Withdrawal", "transfer", channel="ATM")
            aid = self.account(c, "Cash")
        for _ in range(2):  # doing it twice must not record the gap twice
            api.set_balance(aid, api.BalanceIn(date=DAY, balance=800))
        with db.tx() as c:
            self.assertEqual(self.cash(c), 800)
            self.assertEqual(analytics.month_totals(c, MONTH)["spending"], 4200)
        api.set_balance(aid, api.BalanceIn(date=DAY, balance=1000))  # more than expected: no spending
        with db.tx() as c:
            self.assertEqual((self.cash(c), analytics.month_totals(c, MONTH)["spending"]), (1000, 4200))

    def test_withdrawal_is_not_paired_with_unrelated_credit(self):
        from finmgr import transfers
        with db.tx() as c:
            self.add(c, -5000, "ATM", "Cash Withdrawal", "transfer", channel="ATM")
            self.add(c, 5000, "SOMEONE", "Other Income", "income", account="Kotak Savings")
            self.assertEqual(transfers.match_transfers(c), 0)


class Review(DBCase):
    def test_tax_tag_follows_category(self):
        with db.tx() as c:
            self.add(c, -9000, "NEWINSURER", "Uncategorized", src="none")
            categorize.set_counterparty_rule(c, "NEWINSURER", "Health Insurance")
            sec = {s["section"]: s["total"] for s in tax.deductions(c, tax.fy_of(DAY))["sections"]}
            self.assertEqual(sec["80D"], 9000)

    def test_tax_tag_is_removed_when_category_changes(self):
        with db.tx() as c:
            t = self.add(c, -9000, "SHOP", "Health Insurance", src="rule")
            c.execute("UPDATE transactions SET tax_tag='80D' WHERE id=?", (t,))
            categorize.set_counterparty_rule(c, "SHOP", "Shopping")
            self.assertIsNone(db.one(c, "SELECT tax_tag FROM transactions")["tax_tag"])


class ChangingARule(DBCase):
    def cats(self):
        return [r["category"] for r in self.query("SELECT category FROM transactions ORDER BY id")]

    def shop(self, n=3):
        with db.tx() as c:
            return [self.add(c, -100 - i, "SHARMA STORE", "Uncategorized", src="none") for i in range(n)]

    def test_changing_again_in_review_updates_past_rows(self):
        self.shop()
        for cat in ("Groceries", "Shopping"):
            r = api.review_assign(api.ReviewIn(counterparty="SHARMA STORE", category=cat))
            self.assertEqual((r["updated"], self.cats()), (3, [cat] * 3))

    def test_changing_again_from_transactions_updates_past_rows(self):
        a, b, _ = self.shop()
        for tid, cat in ((a, "Groceries"), (b, "Shopping")):
            r = api.patch_txn(tid, api.TxnPatch(category=cat, apply_to_counterparty=True))
            self.assertEqual((r["also_updated"], self.cats()), (2, [cat] * 3))

    def test_one_off_choice_is_kept(self):
        a, _, _ = self.shop()
        api.patch_txn(a, api.TxnPatch(category="Travel"))
        api.review_assign(api.ReviewIn(counterparty="SHARMA STORE", category="Shopping"))
        self.assertEqual(self.cats(), ["Travel", "Shopping", "Shopping"])

    def test_deleting_the_rule_sends_rows_back_to_review(self):
        self.shop()
        api.review_assign(api.ReviewIn(counterparty="SHARMA STORE", category="Groceries"))
        api.delete_rule(self.query("SELECT id FROM rules WHERE source='user'")[0]["id"])
        self.assertEqual(self.cats(), ["Uncategorized"] * 3)

    def test_balance_tracking_toggle_reaches_past_rows(self):
        with db.tx() as c:
            self.add(c, -700, "RAHUL SHARMA", "Uncategorized", src="none")
        api.review_assign(api.ReviewIn(counterparty="RAHUL SHARMA", category="", as_person=True))
        pid = self.query("SELECT id FROM people")[0]["id"]
        for on in (True, False):
            api.patch_person(pid, api.PersonPatch(track_balance=on))
            self.assertEqual(self.query("SELECT iou FROM transactions"), [{"iou": int(on)}])

    def test_rule_rows_are_not_turned_into_transfers(self):
        from finmgr import transfers
        self.shop(1)
        api.review_assign(api.ReviewIn(counterparty="SHARMA STORE", category="Groceries"))
        with db.tx() as c:
            self.add(c, 100, "PAYMENT", "Credit Card Payment", "cc_payment", account="Kotak Credit Card")
            self.assertEqual(transfers.match_transfers(c), 0)

    def test_old_databases_are_unlocked(self):
        self.shop()
        api.review_assign(api.ReviewIn(counterparty="SHARMA STORE", category="Groceries"))
        with db.tx() as c:
            c.execute("UPDATE transactions SET cat_source='user'")
            c.execute("UPDATE transactions SET category='Travel' WHERE id=(SELECT MIN(id) FROM transactions)")
            c.execute("PRAGMA user_version = 1")
        db.init_db()
        api.review_assign(api.ReviewIn(counterparty="SHARMA STORE", category="Shopping"))
        self.assertEqual(self.cats(), ["Travel", "Shopping", "Shopping"])


class Iou(DBCase):
    def test_survives_settings_change(self):
        with db.tx() as c:
            t = self.add(c, -700, "RAHUL SHARMA", "People & P2P", "p2p")
            categorize.reclassify(c)
        api.patch_txn(t, api.TxnPatch(iou=True))
        api.put_settings({"employers": ["ACME"]})
        self.assertEqual(self.query("SELECT iou FROM transactions"), [{"iou": 1}])
        pid = self.query("SELECT id FROM people")[0]["id"]
        api.not_a_person(pid, api.MerchantIn(category="Groceries"))  # still convertible to a shop
        self.assertEqual(self.query("SELECT category, kind, iou FROM transactions"),
                         [{"category": "Groceries", "kind": "expense", "iou": 0}])

    def test_logged_loan_is_not_spending(self):
        with db.tx() as c:
            p = categorize.ensure_person(c, "RAHUL SHARMA")
            c.execute("UPDATE people SET track_balance=1, relation='friend'")
            aid = self.account(c, "HSBC Savings")
        api.add_transaction(api.ManualTxnIn(date=DAY, account_id=aid, amount=500, description="lent", person_id=p["id"]))
        with db.tx() as c:
            categorize.reclassify(c)
            self.assertEqual(analytics.month_totals(c, MONTH)["spending"], 0)
            self.assertEqual(analytics.people(c)[0]["balance"], 500)


class PdfAndExcel(DBCase):
    def store(self, *txns):
        with db.tx() as c:
            imp = c.execute("INSERT INTO imports(filename, sha256, status) VALUES ('f', 'x', 'ok')").lastrowid
            return store_statement(c, ParsedStatement("hsbc", "savings", "t", list(txns)), imp,
                                   self.account(c, "HSBC Savings"))[:2]

    def row(self, desc, amount=-245.0, balance=None):
        return RawTxn(date=DAY, description=desc, amount=amount, balance=balance)

    def test_same_payment_by_reference(self):
        self.assertEqual(self.store(self.row("UPI20261021000420773\n666017197959\nZEPTO")), (1, 0))
        self.assertEqual(self.store(self.row("TRANSFER\nUPI20261021000420773\n666017197959\nZEPTO MARKETPLACE")), (0, 1))

    def test_same_payment_by_balance(self):
        self.store(self.row("INTEREST", 12.0, 1012.0))
        self.assertEqual(self.store(self.row("CREDIT INTEREST", 12.0, 1012.0)), (0, 1))

    def test_different_payments_are_kept(self):
        self.store(self.row("UPI\n666017197959\nZEPTO", balance=900.0))
        self.assertEqual(self.store(self.row("UPI\n777017197959\nZEPTO", balance=655.0), self.row("CHAI")), (2, 0))

    def test_one_row_matches_only_once(self):
        a = self.row("UPI\n666017197959\nZEPTO")
        self.store(a)
        self.assertEqual(self.store(self.row("X 666017197959"), a), (1, 1))

    def test_identical_rows_in_one_file_are_two_payments(self):
        a = self.row("UPI\n666017197959\nZEPTO")
        self.store(a)
        self.assertEqual(self.store(a, a), (1, 1))
