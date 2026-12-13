@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py -3 ai_usage.py --connect claude & pause & exit /b)
python ai_usage.py --connect claude
pause
