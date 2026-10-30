@echo off
rem Double-click to start. First run creates the venv and installs packages (needs internet once).
cd /d %~dp0
if not exist .venv (
    py -3.11 -m venv .venv || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\pip install -r requirements.txt
)
start "" http://localhost:8000
.venv\Scripts\uvicorn backend.app:app --host 127.0.0.1 --port 8000
pause
