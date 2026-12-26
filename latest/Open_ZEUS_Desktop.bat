@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This writes the new page, opens MetaTrader if it is closed, then opens the window.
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
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/72544c795d81b6af209b871fe07c1933fb2d11e9/latest"
powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/signals_engine.py' -OutFile '%CD%\src\zeus3\v19\signals_engine.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/signals_page.py' -OutFile '%CD%\src\zeus3\v19\signals_page.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/desk_rules.py' -OutFile '%CD%\src\zeus3\v19\desk_rules.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/book_amend.py' -OutFile '%CD%\src\zeus3\v19\book_amend.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/private_book.py' -OutFile '%CD%\src\zeus3\v19\private_book.py'"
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
findstr /C:"The old touch is off" "%CD%\src\zeus3\v19\signals_engine.py" >nul
if errorlevel 1 (
  echo The download was not the new page.
  pause
  exit /b 2
)
findstr /C:"def check_signal" "%CD%\src\zeus3\v19\signals_engine.py" >nul
if errorlevel 1 (
  echo The download was not the new page.
  pause
  exit /b 2
)
echo The signals page is the new one. The old wall touch is off. Early chase is in the file.
echo.
echo Checking MetaTrader.
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { exit 0 } else { exit 1 }"
if not errorlevel 1 (
  echo MetaTrader is already open. It was left as it is.
  goto aftermt5
)
echo MetaTrader is not open. Opening it.
set "TERM="
if exist "%CD%\ZEUS_TERMINAL_PATH.txt" set /p TERM=<"%CD%\ZEUS_TERMINAL_PATH.txt"
if defined TERM if exist "!TERM!" goto openmt5
set "TERM=C:\Users\madex\OneDrive\Desktop\MetaTrader 5 - Copy\terminal64.exe"
if exist "!TERM!" goto openmt5
set "TERM=C:\MT5\terminal64.exe"
if exist "!TERM!" goto openmt5
set "TERM=%ProgramFiles%\MetaTrader 5\terminal64.exe"
if exist "!TERM!" goto openmt5
echo MetaTrader was not found, so it was not opened.
echo Log into MetaTrader yourself. ZEUS will still open.
goto aftermt5
:openmt5
echo Opening !TERM!
set "ZEUS3_MT5_TERMINAL_PATH=!TERM!"
powershell -NoProfile -Command "Start-Process -FilePath $env:ZEUS3_MT5_TERMINAL_PATH"
echo Waiting for MetaTrader.
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..25){ if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { $ok=$true; break }; Start-Sleep 1 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 (
  echo MetaTrader did not show. Log in yourself. ZEUS will still open.
) else (
  echo MetaTrader is open. Log in if it asks.
)
:aftermt5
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
pause
exit /b 0
