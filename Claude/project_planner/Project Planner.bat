@echo off
REM Double-click to start Project Planner (http://127.0.0.1:5050).
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw launch.py & exit /b)
where python >nul 2>nul && (start "Project Planner" /min python launch.py & exit /b)
echo Python 3 is not installed. Get it from https://www.python.org/downloads/
pause
