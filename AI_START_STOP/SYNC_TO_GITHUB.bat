@echo off
title RR_REPO - Sync Projects & Apps to GitHub
cd /d "C:\Users\raghurammtk\Documents\RR_REPO"

echo Staging projects, apps, and scripts...
git add projects/ apps/ scripts/ ai-stack/docker-compose.yml ai-stack/litellm_config.yaml *.bat
git commit -m "Auto-sync AI projects and apps - %date% %time%"
git push -u origin main

echo.
echo Sync complete.
pause