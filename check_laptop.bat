@echo off
rem Checks this laptop can run the camp, using made-up data. Real camp data is not touched.
cd /d "%~dp0"
call "%~dp0setup.bat" || goto :end
.venv\Scripts\python tools\check_laptop.py
:end
pause
