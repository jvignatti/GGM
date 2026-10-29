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

%PY% "scraper\set_credentials.py"
echo.
pause
exit /b 0
