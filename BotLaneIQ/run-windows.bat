@echo off
setlocal
cd /d "%~dp0"
if exist "runtime\pythonw.exe" (
  start "" "runtime\pythonw.exe" "%~dp0desktop.py"
  exit /b
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "%~dp0desktop.py"
) else (
  py -3.13 "%~dp0desktop.py"
)
if errorlevel 1 pause
