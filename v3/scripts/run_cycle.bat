@echo off
rem One GGM cycle. Run by Task Scheduler every 30 min, 07:00-17:00 Mon-Fri.
rem Outside that window the script records "outside_hours" and exits without
rem touching the browser. Exit codes: 0 ok/quiet, 2 session expired, 1 failure.
cd /d "%~dp0"
py master_scrape_v3.py --cycle >> "%~dp0..\data\cycle.log" 2>&1
exit /b %ERRORLEVEL%
