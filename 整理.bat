@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

call pc\run-python.bat pc\archive.py --confirm
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo [ERROR] Archive failed. Check the messages above.
  echo To install dependencies, run: pc\run-python.bat -m pip install -r pc\requirements-archive.txt
)
pause
exit /b %RC%
