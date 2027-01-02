@echo off
rem Double-click to open the tolerance stack UI. Close this window to stop it.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No .venv folder found. Set it up first:
  echo   python -m venv .venv
  echo   .venv\Scripts\python.exe -m pip install -e ".[dev]"
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m tolerance_stack.web %*
if errorlevel 1 pause
