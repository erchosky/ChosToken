@echo off
rem Doble clic en Windows: abre el panel de uso de IA sin dejar consola abierta.
cd /d "%~dp0"
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 (
    where pyw >nul 2>nul && (start "" pyw -3 ai_usage.py & exit /b 0)
    py -3 ai_usage.py
    exit /b %errorlevel%
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 (
    for /f "delims=" %%P in ('python -c "import os,sys; w=os.path.join(os.path.dirname(sys.executable),'pythonw.exe'); print(w if os.path.isfile(w) else '')" 2^>nul') do (
        if not "%%P"=="" (start "" "%%P" ai_usage.py & exit /b 0)
    )
    python ai_usage.py
    exit /b %errorlevel%
)
echo Necesitas Python 3.9 o superior: https://www.python.org/downloads/
echo Durante la instalacion marca la casilla "Add python.exe to PATH".
pause
