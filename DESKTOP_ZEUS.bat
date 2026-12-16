@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This file is the small launcher. It does not send an order.
echo.

set "ROOT=%~dp0"
if not exist "%ROOT%runtime\python\python.exe" (
  echo This file is not inside the ZEUS folder. Looking for it...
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
  echo Put DESKTOP_ZEUS.bat in the folder that contains the runtime folder, then double-click it again.
  pause
  exit /b 2
)
cd /d "%ROOT%"
echo ZEUS folder: %CD%
if not exist "%CD%\src\zeus3\v19" mkdir "%CD%\src\zeus3\v19"
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/main/amend"
echo Copying the five pages. This is a small download, not a 200000 character file.
curl.exe -fsSL -o "%CD%\src\zeus3\v19\private_book.py" "%BASE%/private_book.py"
if errorlevel 1 goto downfail
curl.exe -fsSL -o "%CD%\src\zeus3\v19\desk_rules.py" "%BASE%/desk_rules.py"
if errorlevel 1 goto downfail
curl.exe -fsSL -o "%CD%\src\zeus3\v19\signals_engine.py" "%BASE%/signals_engine.py"
if errorlevel 1 goto downfail
curl.exe -fsSL -o "%CD%\src\zeus3\v19\gold_bot.py" "%BASE%/gold_bot.py"
if errorlevel 1 goto downfail
curl.exe -fsSL -o "%CD%\src\zeus3\v19\signals_page.py" "%BASE%/signals_page.py"
if errorlevel 1 goto downfail
echo Pages copied.
echo Stopping the old server so the new pages load.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
set "PYTHONPATH=%CD%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
set "PY=%CD%\runtime\python\python.exe"
echo Starting the server.
powershell -NoProfile -Command "Start-Process -FilePath '%PY%' -WorkingDirectory '%CD%' -WindowStyle Minimized -ArgumentList '-u','-m','zeus3.v19.web'"
echo Waiting up to 30 seconds for it to answer.
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..30){ try { $r=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8783/' -TimeoutSec 2; if($r.StatusCode -lt 500){ $ok=$true; break } } catch {} ; Start-Sleep -Seconds 1 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 goto serve_fail
echo Server answered. Opening the window.
if exist "%CD%\zeus_desktop.py" (
  "%PY%" "%CD%\zeus_desktop.py"
) else (
  echo Open http://127.0.0.1:8783/v19/private
)
echo.
pause
exit /b 0
:downfail
echo.
echo The pages did not copy. Leave this window open and send it to me.
pause
exit /b 2
:serve_fail
echo.
echo The server did not answer within 30 seconds. It used to be fast because the old server was already running.
echo This launcher stops that server so the new pages load. Look for a minimized window titled python or ZEUS.
echo Leave this window open and send it to me.
pause
exit /b 1
