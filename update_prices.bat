@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (".venv\Scripts\python.exe" update_prices.py) else (py -3 update_prices.py || python update_prices.py)
pause
