@echo off
cd /d "%~dp0"
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && (py -3 ai_usage.py --connect claude & pause & exit /b)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && (python ai_usage.py --connect claude & pause & exit /b)
echo Necesitas Python 3.9 o superior: https://www.python.org/downloads/  (marca "Add python.exe to PATH")
pause
