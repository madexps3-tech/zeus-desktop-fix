@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This file downloads the new page, then opens it.
echo It uses the MetaTrader that is already open, on any broker.
echo It starts MetaTrader only when none is open.
echo It does not send an order by itself.
echo.

set "ROOT=%~dp0"
if not exist "%ROOT%runtime\python\python.exe" (
  echo This file is not in the ZEUS folder. Looking for it...
  set "ROOT="
  for /f "delims=" %%F in ('dir /s /b "%USERPROFILE%\python.exe" 2^>nul') do (
    echo %%F | findstr /i "\runtime\python\python.exe" >nul
    if not errorlevel 1 if not defined ROOT (
      set "PYDIR=%%~dpF"
      set "ROOT=!PYDIR!..\.."
    )
  )
)
if defined ROOT if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not exist "%ROOT%\runtime\python\python.exe" (
  echo.
  echo Could not find the ZEUS folder.
  echo Put this file in the folder that contains the runtime folder, then double-click it again.
  pause
  exit /b 2
)
cd /d "%ROOT%"
echo ZEUS folder: %CD%
if not exist "%CD%\src\zeus3\v19" mkdir "%CD%\src\zeus3\v19"
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/4a89ce3a56117033e79496b6c1d34d36fa5f5f01/latest"
set "ALT=https://cdn.jsdelivr.net/gh/madexps3-tech/zeus-desktop-fix@4a89ce3a56117033e79496b6c1d34d36fa5f5f01/latest"
set "ZEUS_URL=http://127.0.0.1:8783/v19/signals"
echo Copying the page.
call :get desk_rules.py
if errorlevel 1 goto downfail
call :get book_amend.py
if errorlevel 1 goto downfail
call :get signals_engine.py
if errorlevel 1 goto downfail
call :get signals_page.py
if errorlevel 1 goto downfail
echo Checking the page.
"%CD%\runtime\python\python.exe" -c "import ast, pathlib; root=pathlib.Path(r'%CD%')/'src'/'zeus3'/'v19'; names=['desk_rules.py','book_amend.py','signals_engine.py','signals_page.py']; [ast.parse((root/name).read_text(encoding='utf-8')) for name in names]; desk=(root/'desk_rules.py').read_text(encoding='utf-8'); engine=(root/'signals_engine.py').read_text(encoding='utf-8'); page=(root/'signals_page.py').read_text(encoding='utf-8'); assert 'def _keep_first' in engine; assert 'The first close is still the order.' in engine; assert 'def _value_place' in desk; assert 'market_on = bool(pushed)' in desk; assert 'r.market_on===true' in page; print('Page ok')"
if errorlevel 1 goto badpages
set "PY=%CD%\runtime\python\python.exe"
set "PYTHONPATH=%CD%\src"
call :up
if not errorlevel 1 goto openpage
echo The page is not up yet. Starting it.
if exist "%CD%\zeus_probe.py" (
  echo Finding MetaTrader.
  "%PY%" "%CD%\zeus_probe.py"
)
set "ZEUS3_MT5_TERMINAL_PATH="
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { exit 0 } else { exit 1 }"
if not errorlevel 1 goto mt5ready
if not exist "%CD%\ZEUS_TERMINAL_PATH.txt" goto nomt5
set /p ZEUS3_MT5_TERMINAL_PATH=<"%CD%\ZEUS_TERMINAL_PATH.txt"
echo No MetaTrader is open. Starting the saved one.
powershell -NoProfile -Command "Start-Process -FilePath $env:ZEUS3_MT5_TERMINAL_PATH"
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..40){ if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { $ok=$true; break }; Start-Sleep 1 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 goto nomt5
echo Waiting for MetaTrader to finish opening.
timeout /t 15 /nobreak >nul
:mt5ready
echo Using the MetaTrader that is open. Any broker.
echo Stopping the old ZEUS window so this page loads.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
echo Starting ZEUS. Leave the ZEUS Server window open.
start "ZEUS Server" /D "%CD%" "%PY%" -u -m zeus3.v19.web
echo Waiting until the server is listening.
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..90){ try { $c=New-Object System.Net.Sockets.TcpClient; $iar=$c.BeginConnect('127.0.0.1',8783,$null,$null); if($iar.AsyncWaitHandle.WaitOne(500) -and $c.Connected){ $c.EndConnect($iar); $c.Close(); $ok=$true; break } else { $c.Close() } } catch {} ; Start-Sleep -Milliseconds 500 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 goto serve_fail
:openpage
echo Opening the signals page.
start "" "%ZEUS_URL%"
echo.
echo The signals page should be open in the browser.
echo Leave the window titled ZEUS Server open.
echo If the browser did not appear, open this address:
echo %ZEUS_URL%
pause
exit /b 0
:up
powershell -NoProfile -Command "try { $c=New-Object System.Net.Sockets.TcpClient; $iar=$c.BeginConnect('127.0.0.1',8783,$null,$null); if($iar.AsyncWaitHandle.WaitOne(1000) -and $c.Connected){ $c.EndConnect($iar); $c.Close(); exit 0 } else { $c.Close(); exit 1 } } catch { exit 1 }"
exit /b %ERRORLEVEL%
:get
set "NAME=%~1"
curl.exe -fsSL --retry 2 -o "%CD%\src\zeus3\v19\%NAME%" "%BASE%/%NAME%"
if not errorlevel 1 exit /b 0
echo First link failed for %NAME%. Trying the other link.
curl.exe -fsSL --retry 2 -o "%CD%\src\zeus3\v19\%NAME%" "%ALT%/%NAME%"
if not errorlevel 1 exit /b 0
echo Could not copy %NAME%
exit /b 1
:nomt5
echo.
echo MetaTrader is not open, and there is no saved path.
echo Open the broker you want, then double-click this file again.
pause
exit /b 1
:downfail
echo.
echo The page did not copy. Leave this window open.
pause
exit /b 2
:badpages
echo.
echo The copied page is not the new one. The server was not started.
pause
exit /b 2
:serve_fail
echo.
echo The server is not listening yet. If the ZEUS Server window shows the V1.9 URL, the page is this address:
echo %ZEUS_URL%
start "" "%ZEUS_URL%"
pause
exit /b 1
