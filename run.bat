@echo off
setlocal
cd /d "%~dp0"
title HUNGER Price Overlay

if not exist ".venv\Scripts\python.exe" (
    echo First run: setting up Python environment, this takes a minute...
    py -3.12 -m venv .venv 2>nul || py -3.13 -m venv .venv 2>nul || py -3.14 -m venv .venv 2>nul || py -3.11 -m venv .venv 2>nul
    if not exist ".venv\Scripts\python.exe" (
        echo.
        echo Python was not found. Install Python 3.12 from https://www.python.org/downloads/
        echo and tick "Add python.exe to PATH" during setup, then run this again.
        pause
        exit /b 1
    )
)
if not exist ".venv\installed.txt" (
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || (echo Install failed. & pause & exit /b 1)
    echo ok> ".venv\installed.txt"
)
".venv\Scripts\python.exe" main.py
pause
