@echo off
setlocal
cd /d "%~dp0"
title Building HUNGER Price Overlay .exe
echo Building HUNGER Price Overlay.exe - this takes a few minutes the first time.
echo.
set PY=.venv\Scripts\python.exe

rem Rebuild the environment if it is missing, broken, or on an unsupported Python.
if exist "%PY%" (
    "%PY%" -c "import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,14) else 1)" 2>nul || goto :reset
    "%PY%" -m pip --version >nul 2>&1 || goto :reset
    goto :install
)
goto :create

:reset
echo Existing .venv is broken or uses an unsupported Python - recreating it...
rmdir /s /q .venv

:create
for %%V in (3.12 3.13 3.14 3.11) do (
    if not exist "%PY%" py -%%V -m venv .venv >nul 2>&1
)
if not exist "%PY%" (
    echo.
    echo Could not find Python 3.11 - 3.14.  Install one with:   py install 3.12
    echo ^(Python 3.15 can't be used yet: the OCR engine has no 3.15 build.^)
    pause
    exit /b 1
)
"%PY%" -m pip --version >nul 2>&1 || "%PY%" -m ensurepip >nul 2>&1

:install
"%PY%" -c "import sys; print('Using Python', sys.version.split()[0])"
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt pyinstaller || (echo Install failed. & pause & exit /b 1)
echo ok> ".venv\installed.txt"

set OUT=dist\HUNGER Price Overlay
if exist "%OUT%" rmdir /s /q "%OUT%"

"%PY%" -m PyInstaller --noconfirm --clean --noconsole --name "HUNGER Price Overlay" ^
    --collect-all rapidocr_onnxruntime --collect-binaries onnxruntime ^
    --distpath dist --workpath build main.py || (echo Build failed. & pause & exit /b 1)

"%PY%" -m PyInstaller --noconfirm --clean --onefile --console --name "Update Prices" ^
    --distpath "%OUT%" --workpath build update_prices.py || (echo Build failed. & pause & exit /b 1)

xcopy /E /I /Y data "%OUT%\data" >nul
copy /Y config.json "%OUT%\" >nul
copy /Y vendor_prices.csv "%OUT%\" >nul
copy /Y README.md "%OUT%\" >nul

echo.
echo ============================================================
echo  Done!  Your app is in:  %CD%\%OUT%
echo  Double-click "HUNGER Price Overlay.exe" to start it.
echo  You can move that whole folder anywhere (keep its files together).
echo ============================================================
explorer "%OUT%"
pause
