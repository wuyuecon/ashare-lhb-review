@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "workspace\scripts\launch.py"
  goto done
)
where python >nul 2>nul
if not errorlevel 1 (
  python "workspace\scripts\launch.py"
  goto done
)
py -3 "workspace\scripts\launch.py"
:done
if errorlevel 1 pause
