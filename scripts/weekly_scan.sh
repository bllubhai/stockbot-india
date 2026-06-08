#!/usr/bin/env bash
#
# Weekly headless StockBot scan.
# ---------------------------------------------------------------------------
# Runs a full Nifty 500 scan with no budget prompt and appends one
# forward-return data point per stock to data/scan_history.jsonl. Each weekly
# run adds another observation window for validate_thresholds.py / refit_weights.py
# to learn from — this is how the model accumulates the data it needs to
# self-calibrate.
#
# Invoked by launchd (see install_scheduler.sh) or runnable by hand.
# ---------------------------------------------------------------------------
set -euo pipefail

# Project root = parent of this script's dir, resolved regardless of CWD.
PROJ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJ"

mkdir -p logs
TS="$(date +%Y%m%d_%H%M%S)"
LOG="logs/scan_${TS}.log"

PY="$PROJ/venv/bin/python"
if [[ ! -x "$PY" ]]; then
    echo "venv python not found at $PY — run setup.sh first" >&2
    exit 1
fi

echo "[$(date)] starting weekly headless scan" | tee -a "$LOG"
"$PY" main.py --no-prompt >> "$LOG" 2>&1
echo "[$(date)] done — history at data/scan_history.jsonl" | tee -a "$LOG"

# Keep only the last 20 scan logs.
ls -1t logs/scan_*.log 2>/dev/null | tail -n +21 | xargs -I {} rm -f {} || true
