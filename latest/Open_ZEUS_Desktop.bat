@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This writes the new page, then opens the window.
echo.

set "ROOT=%~dp0"
if not exist "%ROOT%runtime\python\python.exe" (
  echo This file is not in the ZEUS folder. Looking for it...
  set "ROOT="
  for /f "delims=" %%F in ('dir /s /b "%USERPROFILE%\python.exe" 2^>nul') do (
    echo %%F | findstr /i "\runtime\python\python.exe" >nul
    if not errorlevel 1 if not defined ROOT (
      set "PYDIR=%%~dpF"
      set "ROOT=!PYDIR!..\..\"
    )
  )
)
if not exist "%ROOT%runtime\python\python.exe" (
  echo.
  echo Could not find the ZEUS folder.
  echo Put this file in the folder that contains the runtime folder, then double-click it again.
  echo.
  pause
  exit /b 2
)
cd /d "%ROOT%"
echo ZEUS folder: %CD%
echo Close the window titled ZEUS Server if it is open.
echo.
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/04fba20/latest"
powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/signals_engine.py' -OutFile '%CD%\src\zeus3\v19\signals_engine.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/signals_page.py' -OutFile '%CD%\src\zeus3\v19\signals_page.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/desk_rules.py' -OutFile '%CD%\src\zeus3\v19\desk_rules.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/book_amend.py' -OutFile '%CD%\src\zeus3\v19\book_amend.py'"
if errorlevel 1 (
  echo The new page did not download. You need an internet connection once.
  pause
  exit /b 2
)
findstr /C:"chase_early" "%CD%\src\zeus3\v19\signals_engine.py" >nul
if errorlevel 1 (
  echo The download was not the new page.
  pause
  exit /b 2
)
echo The signals page is the new one. Early chase is in the file.
echo.
set "ZEUS3_PYTHON=%CD%\runtime\python\python.exe"
"%ZEUS3_PYTHON%" -c "import webview" >nul 2>&1
if errorlevel 1 (
  echo Installing the desktop window toolkit. This does not install Chrome or Edge.
  "%ZEUS3_PYTHON%" -m pip install pywebview
  if errorlevel 1 (
    echo Could not install pywebview. You need an internet connection once.
    pause
    exit /b 2
  )
)
set "PYTHONPATH=%CD%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
netstat -ano | findstr ":8783" | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo.
  echo The new files are in place. ZEUS is still the old window.
  echo Close the window titled ZEUS Server, then double-click this file again.
  echo.
  pause
  exit /b 1
)
echo Starting ZEUS. The window opens on Private. Desk is the link on that page.
echo Leave the ZEUS Server window open. Closing it stops the orders.
start "ZEUS Server" /D "%CD%" "%ZEUS3_PYTHON%" -u -m zeus3.v19.web
"%ZEUS3_PYTHON%" "%CD%\zeus_desktop.py"
echo.
echo The window has closed. ZEUS Server is still running, so orders can continue.
echo Close the window titled ZEUS Server when you want it to stop.
echo MetaTrader must stay logged in on this machine.
pause
exit /b 0
