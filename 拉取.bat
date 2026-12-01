@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ===== Pull exported photos from phone to PC. Edit DEST below. =====
rem ===== Keep using the SAME DEST folder (resume/verify rely on it). =====
set "DEST=E:\projects\PhotoExport"

rem ===== Resolve Python without trusting PATH: Explorer can hold a stale
rem ===== environment after PATH changes, which makes "python" vanish here.
set "PYEXE="
set "PYARGS="
py -3 -V >nul 2>&1 && (set "PYEXE=py" & set "PYARGS=-3")
if not defined PYEXE (
  python -V >nul 2>&1 && (set "PYEXE=python")
)
if not defined PYEXE (
  for %%P in (
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
    "%ProgramFiles%\Python312\python.exe"
    "%ProgramFiles%\Python311\python.exe"
    "%ProgramFiles%\Python310\python.exe"
  ) do (
    if not defined PYEXE if exist "%%~P" set "PYEXE=%%~P"
  )
)
if not defined PYEXE (
  echo.
  echo [ERROR] Python 3 not found. Install Python 3 from python.org and tick
  echo         "Add python.exe to PATH", then double-click this bat again.
  pause
  exit /b 1
)

echo ==========================================
echo   Photo Export - pull from phone
echo   Dest folder: %DEST%
echo ==========================================
echo.
"%PYEXE%" %PYARGS% pc\pull.py --dest "%DEST%" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo [ERROR] pull failed with exit code %RC% - read the messages above.
) else (
  echo Done. Files are in %DEST%
)
pause
