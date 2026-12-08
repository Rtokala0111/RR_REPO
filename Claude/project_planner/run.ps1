# Starts Project Planner on http://127.0.0.1:5050
Set-Location $PSScriptRoot
python -m pip install --only-binary=:all: -q -r requirements.txt
Start-Process "http://127.0.0.1:5050"
python app.py
