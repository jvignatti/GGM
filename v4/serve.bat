@echo off
rem GGM: dashboard and run controls on http://127.0.0.1:8765/ . Close the server window to stop.
cd /d "%~dp0"
rem Runs started from the dashboard sign in to GEARS by themselves (headless, OS keyring 'ggm-gears').
rem GGM_CDP_URL (attach to a hand-opened GEARS window) is for developer tests only: never inherit it here.
set GGM_CDP_URL=
start "GGM server" py -m ggm serve %*
timeout /t 2 >nul
start "" http://127.0.0.1:8765/
