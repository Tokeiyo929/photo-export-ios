@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo   Photo Export - pull from phone
echo ==========================================
echo.
call pc\run-python.bat pc\pull.py %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo [ERROR] pull failed with exit code %RC% - read the messages above.
)
pause
exit /b %RC%
