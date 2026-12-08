@echo off
REM Schedule this in Windows Task Scheduler for 09:00, Monday-Friday.
cd /d %~dp0
call .venv\Scripts\activate
python main.py login
python main.py run
pause
