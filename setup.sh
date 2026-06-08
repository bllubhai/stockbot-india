#!/bin/bash
# ============================================================
# StockBot India — Setup Script
# ============================================================
echo ""
echo "╔═══════════════════════════════════════╗"
echo "║   StockBot India — Setup              ║"
echo "╚═══════════════════════════════════════╝"
echo ""

# Check Python
python3 --version 2>/dev/null || { echo "ERROR: Python 3 not found. Install from python.org"; exit 1; }

# Create virtual environment
echo "→ Creating virtual environment..."
python3 -m venv venv

# Activate and install
echo "→ Installing dependencies..."
source venv/bin/activate 2>/dev/null || . venv/Scripts/activate 2>/dev/null

pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

echo ""
echo "✅ Setup complete!"
echo ""
echo "HOW TO RUN:"
echo "  # Activate environment first:"
echo "  source venv/bin/activate        (Mac/Linux)"
echo "  venv\\Scripts\\activate           (Windows)"
echo ""
echo "  # Run full scheduler (auto-scans at market open/close):"
echo "  python main.py"
echo ""
echo "  # Run single one-time scan:"
echo "  python main.py --once"
echo ""
echo "  # Deep dive one stock:"
echo "  python main.py --ticker RELIANCE"
echo "  python main.py --ticker TCS"
echo ""
