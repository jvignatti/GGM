@echo off
rem GGM dashboard: serve THIS folder (v3/) on http://127.0.0.1:8765/ and open it.
rem Frees the port first. A http.server started from any other folder (as happened on
rem 2026-11-09 from C:\Users\JC) answers on 8765 with that folder's listing instead of
rem GGM; see docs\AUDIT-2026-11-11.md, E1. Local only: binds 127.0.0.1.
cd /d "%~dp0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8765 " ^| findstr LISTENING') do (
  echo Stopping process %%p that holds port 8765
  taskkill /PID %%p /F >nul 2>&1
)
echo Serving %cd% at http://127.0.0.1:8765/  (close the server window to stop)
rem serve.py = http.server plus a no-cache header, so browsers never keep an old page after an update (2026-12-04)
start "GGM server (127.0.0.1:8765)" py serve.py
timeout /t 2 >nul
start "" http://127.0.0.1:8765/
