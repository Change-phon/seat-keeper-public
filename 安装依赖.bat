@echo off
setlocal
cd /d "%~dp0"
title Seat Keeper - Install Dependencies

set "PY="
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY goto no_python

echo.
echo Installing dependencies with %PY% ...
echo The first install downloads about 100 MB. Keep the network on.
echo.
%PY% -m pip install --upgrade pip
%PY% -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto failed

echo.
echo [OK] Dependencies installed.
echo Now run the Start .bat file.
pause
exit /b 0

:no_python
echo.
echo [ERROR] Python was not found.
echo.
echo This app requires Python 3.10 or newer.
echo Download: https://www.python.org/downloads/
echo During installation, check "Add python.exe to PATH".
echo.
start "" "https://www.python.org/downloads/"
pause
exit /b 1

:failed
echo.
echo [ERROR] Dependency installation failed.
echo Check the network and the error messages above.
echo.
pause
exit /b 1
