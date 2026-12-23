# Fin Manager

A local personal finance dashboard. Drop in your monthly bank and card statements and it categorizes
everything, finds subscriptions, tracks people, investments, net worth and tax.

## Run

**Mac app:** open **Fin Manager** from Applications, Spotlight or the Dock. To build or reinstall it
(for example after changing the dashboard code), run:

```bash
./macapp/build.sh
```

The app menu has two options:
- **Open at Login:** starts in the menu bar when you log in.
- **Keep Running in Background:** closing the window leaves a menu bar icon, and the inbox is still watched.

Quitting (⌘Q) stops everything. Engine logs are in `~/Library/Logs/Fin Manager.log`.

**From a terminal:** run `./run.sh`, then open http://127.0.0.1:8765.

## Offline

Everything runs offline. Claude is off by default (Settings → Claude), so nothing leaves this Mac. The only
feature that uses the internet is **Refresh prices** on the Investments page, and only when you click it.

## Monthly routine

1. Download statements (HSBC, Kotak savings, Kotak card, Yes Bank card, CAMS/KFintech CAS, NSDL/CDSL CAS).
2. Save them into `data/inbox/`, or drag them onto the **Import statements** page.
3. Open **Review** to teach it any new payees. You do this once per payee.

Imported files are moved to `data/archive/YYYY-MM/`. Files that couldn't be read go to `data/failed/`,
where you can retry them, for example with a PDF password.

## What it understands

| Input | How |
|---|---|
| Bank/card CSV, XLS, XLSX (including XLSX files with a `.csv` extension and HTML-as-XLS) | Header detection (Date / Narration / Debit / Credit / Balance) |
| PDF statements | Unlocked with Keychain passwords → table parser → line parser → Claude fallback |
| CAMS / KFintech CAS | `casparser`: holdings, transactions, capital gains |
| NSDL / CDSL CAS | `casparser`: stocks, demat mutual funds, bonds, NPS |
| Zerodha / Groww tradebook | FIFO lots for cost basis and stock capital gains |

## How classification works

1. Your own corrections (saved as rules) and rules Claude learned.
2. Transfers to or from your own name → self transfer (Settings → About you).
3. Credits from your employer → salary.
4. About 300 seed merchant rules for Indian merchants (Zepto, Swiggy, HPCL, IRCTC, Anthropic…).
5. UPI payments to individual names → People. Mark each person as a friend (track balance), someone you pay, or actually a shop.
6. Anything left goes to Claude (if enabled), and the answer is saved as a rule.

After that, money moving between your own accounts is paired up: card bill payments and self transfers
are excluded from spending. Refunds take the category of the original purchase.

## CLI

```bash
.venv/bin/python -m finmgr import path/to/statement.pdf   # import without moving the file
.venv/bin/python -m finmgr inbox                          # import data/inbox now
.venv/bin/python -m finmgr refresh                        # refresh NAVs and stock prices
.venv/bin/python -m finmgr categorize                     # ask Claude about unknown payees
```

## Data & privacy

Everything stays in `data/finance.db` on this Mac. PDF passwords and the Anthropic API key live in the
macOS Keychain. With Claude enabled, payee names, amounts and narrations are sent for categorization.
A full statement PDF is sent only when no local parser can read it.
