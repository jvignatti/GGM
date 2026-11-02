@echo off
rem Registers the "GGM Cycle" task for the current user: every 30 minutes
rem from 07:00 for 10 hours, Monday-Friday. Runs only while you are logged on
rem (the GEARS session lives in your browser) and never wakes the computer.
rem Remove with:  schtasks /Delete /TN "GGM Cycle" /F
schtasks /Create /TN "GGM Cycle" /TR "\"%~dp0run_cycle.bat\"" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 07:00 /RI 30 /DU 10:00 /F
schtasks /Query /TN "GGM Cycle"
