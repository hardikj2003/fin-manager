#!/bin/zsh
# Start Fin Manager: sets up dependencies on first run, rebuilds the dashboard when its
# source changes, then serves it at http://127.0.0.1:8765 and watches data/inbox.
set -e
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
fi

if [ ! -d web/node_modules ]; then
  (cd web && npm install --silent)
fi
if [ ! -f web/dist/index.html ] || [ -n "$(find web/src web/index.html -newer web/dist/index.html 2>/dev/null | head -1)" ]; then
  (cd web && npx vite build --logLevel warn)
fi

exec .venv/bin/python -m finmgr serve "$@"
