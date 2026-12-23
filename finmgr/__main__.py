"""CLI: python -m finmgr serve | import <files...> | inbox | refresh | categorize"""

import argparse
import json
import logging
from pathlib import Path


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="finmgr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the dashboard + inbox watcher")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--host", default="127.0.0.1")
    i = sub.add_parser("import", help="import statement files (they are copied, not moved)")
    i.add_argument("files", nargs="+", type=Path)
    i.add_argument("--password")
    sub.add_parser("inbox", help="import everything in data/inbox")
    sub.add_parser("refresh", help="refresh mutual fund NAVs and stock prices")
    sub.add_parser("categorize", help="ask Claude about uncategorized counterparties")
    a = ap.parse_args()

    from .db import init_db, tx
    init_db()
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run("finmgr.api:app", host=a.host, port=a.port)
    elif a.cmd == "import":
        from .importers import import_file, post_process
        results = [import_file(f, password=a.password, move=False, run_post=False) for f in a.files]
        with tx() as conn:
            post_process(conn)
        print(json.dumps(results, indent=2))
    elif a.cmd == "inbox":
        from .watcher import import_inbox
        print(json.dumps(import_inbox(), indent=2))
    elif a.cmd == "refresh":
        from . import investments, networth
        with tx() as conn:
            print(investments.refresh_prices(conn))
            networth.snapshot(conn)
    elif a.cmd == "categorize":
        from .categorize import llm_categorize_unknown
        with tx() as conn:
            print(llm_categorize_unknown(conn))


if __name__ == "__main__":
    main()
