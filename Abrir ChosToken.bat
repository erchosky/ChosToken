@echo off
rem Doble clic en Windows: abre el panel de uso de IA.
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw -3 ai_usage.py & exit /b)
where py >nul 2>nul && (py -3 ai_usage.py & exit /b)
where python >nul 2>nul && (python ai_usage.py & exit /b)
echo Necesitas Python 3: https://www.python.org/downloads/  (marca "Add python.exe to PATH")
pause
