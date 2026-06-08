@echo off
echo.
echo  StockBot India -- Windows Setup
echo  ================================
echo.

python --version 2>nul || (echo ERROR: Python not found. Install from python.org && pause && exit /b 1)

echo Creating virtual environment...
python -m venv venv

echo Installing dependencies...
call venv\Scripts\activate.bat
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

echo.
echo Setup complete!
echo.
echo HOW TO RUN:
echo   venv\Scripts\activate
echo   python main.py            (full scheduler mode)
echo   python main.py --once     (single scan)
echo   python main.py --ticker RELIANCE
echo.
pause
