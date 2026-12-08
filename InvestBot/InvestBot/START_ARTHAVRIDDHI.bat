@echo off
cd /d %~dp0
title ArthaVriddhi
if not exist .venv (
  echo First run: setting up, this takes 2-3 minutes...
  python -m venv .venv
)
call .venv\Scripts\activate
python -c "import yfinance, pypdf" 2>nul || (pip install -r requirements.txt & pip install -r requirements-optional.txt)
if not exist .env copy .env.example .env
python app.py
pause
