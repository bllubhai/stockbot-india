#!/usr/bin/env bash
# One-time setup: a private Python environment with everything StockBot needs.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

python="$(command -v python3 || true)"
if [[ -z "$python" ]] || ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "StockBot needs Python 3.11 or newer. Get it from https://www.python.org/downloads/ and run this again."
    exit 1
fi

echo "Setting up StockBot. This takes a minute or two..."
"$python" -m venv venv
venv/bin/python -m pip install --quiet --upgrade pip
venv/bin/python -m pip install --quiet -r requirements.txt

echo
echo "Ready. Start StockBot with:"
echo "  source venv/bin/activate"
echo "  python3 main.py"
