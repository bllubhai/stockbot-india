#!/usr/bin/env python3
"""
Launcher for the StockBot India web dashboard.

    python3 web_dashboard.py

Opens a local Streamlit app in your browser showing the latest scan results.
Run a scan first (`python3 main.py`) so there's data to display.
This is a read-only viewer — it never scans or trades.
"""

import os
import sys

import streamlit.web.cli as stcli

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    app = os.path.join(HERE, "web", "app.py")
    sys.argv = ["streamlit", "run", app, "--server.headless=false"]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
