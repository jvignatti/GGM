@echo off
rem GGM: dashboard and run controls on http://127.0.0.1:8765/ . Close the server window to stop.
cd /d "%~dp0"
start "GGM server" py -m ggm serve %*
timeout /t 2 >nul
start "" http://127.0.0.1:8765/
