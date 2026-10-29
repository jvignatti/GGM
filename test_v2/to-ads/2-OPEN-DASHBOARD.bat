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
echo   Starting the dashboard. A browser window will open by itself.
echo   Leave THIS window open while you use it.
echo.
%PY% "serve.py"
if errorlevel 1 (
    echo.
    echo   The dashboard server could not start. Run 1-SETUP.bat first.
    echo.
    pause
)
exit /b 0
