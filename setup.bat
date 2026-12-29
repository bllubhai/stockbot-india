@echo off
rem One-time setup: a private Python environment with everything StockBot needs.
cd /d "%~dp0"

python -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>nul
if errorlevel 1 (
    echo StockBot needs Python 3.11 or newer. Get it from https://www.python.org/downloads/ and run this again.
    pause
    exit /b 1
)

echo Setting up StockBot. This takes a minute or two...
python -m venv venv || goto failed
venv\Scripts\python -m pip install --quiet --upgrade pip || goto failed
venv\Scripts\python -m pip install --quiet -r requirements.txt || goto failed

echo.
echo Ready. Start StockBot with:
echo   venv\Scripts\activate
echo   python main.py
pause
exit /b 0

:failed
echo.
echo Setup did not finish. Check your internet connection and run setup.bat again.
pause
exit /b 1
