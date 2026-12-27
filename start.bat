@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
echo First run: creating Stillwind's local Python environment...
python -m venv .venv
if errorlevel 1 goto fail
echo Installing rendering dependencies. This is only needed once...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail
:run
".venv\Scripts\python.exe" -m stillwind.server %*
if errorlevel 1 pause
exit /b 0
:fail
echo.
echo Setup did not finish. Install Python 3.11+ and check access to PyPI, then run start.bat again.
pause
exit /b 1
