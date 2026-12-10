@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "ROOT=%~dp0"
set "PYTHON=%ROOT%.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo Translation Audit Python environment was not found:
  echo   %PYTHON%
  echo Install the project dependencies, then run this launcher again.
  pause
  exit /b 1
)
"%PYTHON%" "%ROOT%launcher\launch.py" --mode production
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Translation Audit production launcher exited with code %RC%.
  pause
)
exit /b %RC%
