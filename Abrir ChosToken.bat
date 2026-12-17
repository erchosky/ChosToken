@echo off
setlocal
rem El .bat lleva una consola al arrancar. Para abrir desde el Explorador sin consola usa ChosToken.exe.
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 goto from_py
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 goto from_python
echo Necesitas Python 3.9 o superior: https://www.python.org/downloads/
echo Durante la instalacion marca la casilla "Add python.exe to PATH".
pause
exit /b 1

:from_py
call :launch py -3
exit /b %errorlevel%

:from_python
call :launch python
exit /b %errorlevel%

:launch
rem Elige el pythonw.exe del mismo interprete que se acaba de validar.
for /f "delims=" %%P in ('%* -c "import os,sys; print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do (
    if exist "%%P" (
        start "" "%%P" "%~dp0ai_usage.py"
        if not errorlevel 1 exit /b 0
    )
)
echo No se pudo iniciar sin consola. Esta ventana permanecera abierta mientras funcione el panel.
%* "%~dp0ai_usage.py"
exit /b %errorlevel%
