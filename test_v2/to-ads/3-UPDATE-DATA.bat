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
echo   Refreshing the data from grants.vermont.gov
echo ============================================================
echo.
echo   A browser window will open and drive itself. Do not close it
echo   and do not click inside it. This takes roughly 15-30 minutes.
echo.
echo   When it finishes, the dashboard picks up the new data the next
echo   time you reload the page - nothing to copy or rename.
echo.
pause

%PY% "scraper\master_scrape_v2.py"
if errorlevel 1 (
    echo.
    echo   The run FAILED. Nothing was published, so the dashboard still
    echo   shows the last good dataset. Read the messages above, then run
    echo   this again. If it mentions credentials, run set-password.bat.
    echo.
    pause
    exit /b 1
)

echo.
echo   Done. Reload the dashboard in your browser to see the new data.
echo.
pause
exit /b 0
