@echo off
setlocal
cd /d "%~dp0"
title Seat Keeper

set "PY="
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY goto no_python

%PY% -c "import requests, cv2, numpy, playwright, PIL, pystray, cryptography" >nul 2>nul
if errorlevel 1 goto no_deps

set "PYW="
pyw -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PYW=pyw -3"
if not defined PYW (
    where pythonw >nul 2>nul
    if not errorlevel 1 set "PYW=pythonw"
)
if not defined PYW set "PYW=%PY%"

start "" %PYW% "%~dp0run.pyw"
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

:no_deps
echo.
echo [ERROR] Python was found, but dependencies are missing.
echo.
echo Please run the Install Dependencies .bat file first.
echo Wait for it to finish, then run this file again.
echo.
pause
exit /b 1
