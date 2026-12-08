@echo off
cd /d %~dp0
call .venv\Scripts\activate
python main.py stop
echo All new trading halted. Intraday/F&O positions are being exited by the running bot.
echo To allow trading again run:  python main.py resume
pause
