@echo off
title RR_REPO - Stopping Local AI Stack
echo ====================================================
echo   Stopping Open WebUI, LiteLLM, and Ollama
echo ====================================================

cd /d "C:\Users\raghurammtk\Documents\RR_REPO\ai-stack"
docker compose down

taskkill /F /IM ollama.exe 2>NUL
taskkill /F /IM "ollama app.exe" 2>NUL

echo.
echo All AI services stopped cleanly.
pause