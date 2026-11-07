@echo off
rem Creates .venv and installs packages. The marker is written last, so a failed install is retried.
cd /d "%~dp0"
if exist .venv\installed.txt exit /b 0
echo Setting up for the first time. This takes several minutes and needs internet.
if exist .venv goto :install
py -3.14 -m venv .venv
if errorlevel 1 python -m venv .venv
if errorlevel 1 goto :nopython
:install
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 goto :failed
echo done> .venv\installed.txt
exit /b 0
:nopython
echo.
echo You do not need Python. Use CampAttendance-Setup.exe instead: double-click it and say yes.
exit /b 1
:failed
echo.
echo Installing packages failed. Check the internet connection and double-click again.
exit /b 1
