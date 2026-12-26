@echo off
setlocal EnableExtensions
cd /d "%~dp0"
rem ZEUS desktop 2026-12-26. Early unfinished chase on every symbol. Day word. Wall scalp.

set "ZEUS3_ROOT=%CD%"
set "ZEUS3_PYTHON=%ZEUS3_ROOT%\runtime\python\python.exe"
set "ZEUS3_LOG=%ZEUS3_ROOT%\ZEUS3_V19_STARTUP_LOG.txt"

if not exist "%ZEUS3_PYTHON%" (
  echo This file must sit in the ZEUS folder, next to runtime\python\python.exe
  pause
  exit /b 2
)

findstr /C:"chase_early" "%ZEUS3_ROOT%\src\zeus3\v19\signals_engine.py" >nul
if errorlevel 1 (
  echo This folder does not have the new unfinished chase.
  echo Close nothing. The page files in this folder are still the old ones.
  pause
  exit /b 2
)

echo Checking for the desktop window toolkit...
"%ZEUS3_PYTHON%" -c "import webview" >nul 2>&1
if errorlevel 1 (
  echo Installing pywebview into the ZEUS Python. This does not install Chrome or Edge.
  "%ZEUS3_PYTHON%" -m pip install pywebview
  if errorlevel 1 (
    echo Could not install pywebview. You need an internet connection once.
    pause
    exit /b 2
  )
)

echo Starting ZEUS. The window opens on Private. Desk is the link on that page.
echo Leave the ZEUS Server window open. Closing it stops the orders.
set "PYTHONPATH=%ZEUS3_ROOT%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
netstat -ano | findstr ":8783" | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo.
  echo ZEUS is already running. That window is the old code.
  echo Close the window titled ZEUS Server, then double-click this file again.
  echo.
  pause
  exit /b 1
)
start "ZEUS Server" /D "%ZEUS3_ROOT%" "%ZEUS3_PYTHON%" -u -m zeus3.v19.web

"%ZEUS3_PYTHON%" "%~dp0zeus_desktop.py"
echo.
echo The window has closed. ZEUS Server is still running, so orders can continue.
echo Close the window titled ZEUS Server when you want it to stop.
echo MetaTrader must stay logged in on this machine.
pause
exit /b 0
