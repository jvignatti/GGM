@echo off
setlocal
cd /d "%~dp0"

rem Prefer the Windows launcher "py"; fall back to "python" on machines without it.
set "PY=py"
where py >nul 2>&1
if errorlevel 1 set "PY=python"
where %PY% >nul 2>&1
if errorlevel 1 (
    echo.
    echo   Python is not installed, or is not on PATH.
    echo   Install Python 3.9+ from https://www.python.org/downloads/
    echo   and tick "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   STEP 1 of 1 - one-time setup for this machine
echo ============================================================
echo.
echo   Installing Python packages...
echo.
%PY% -m pip install --disable-pip-version-check -r "scraper\requirements.txt"
if errorlevel 1 goto :failed

echo.
echo   Downloading the Chromium browser Playwright drives (~130 MB, once)...
echo.
%PY% -m playwright install chromium
if errorlevel 1 goto :failed

echo.
echo   Checking everything...
%PY% "scraper\check_setup.py"
if errorlevel 1 (
    echo.
    echo   Setup finished, but the check above found problems. Fix those first.
    echo   If it is only the credentials, run set-password.bat.
    echo.
    pause
    exit /b 1
)

echo.
echo   Setup complete. Next: 2-OPEN-DASHBOARD.bat
echo.
pause
exit /b 0

:failed
echo.
echo   Setup FAILED. The most common cause is no internet access,
echo   or a proxy blocking pip. The messages above say which.
echo.
pause
exit /b 1
