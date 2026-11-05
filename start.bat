@echo off
rem Double-click to start. The first run installs packages, so it needs internet once.
cd /d "%~dp0"
call "%~dp0setup.bat" || goto :end
.venv\Scripts\python -m backend.launch
:end
pause
