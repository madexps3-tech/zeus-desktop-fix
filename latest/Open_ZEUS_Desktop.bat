@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This file downloads the new page, then opens the window.
echo It starts MetaTrader only when MetaTrader is not already open.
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
echo Stopping the old ZEUS window so this page loads.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
set "PY=%CD%\runtime\python\python.exe"
if exist "%CD%\zeus_probe.py" (
  echo Finding MetaTrader.
  "%PY%" "%CD%\zeus_probe.py"
)
if not exist "%CD%\ZEUS_TERMINAL_PATH.txt" goto nomt5
set /p ZEUS3_MT5_TERMINAL_PATH=<"%CD%\ZEUS_TERMINAL_PATH.txt"
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { exit 0 } else { exit 1 }"
if not errorlevel 1 (
  echo MetaTrader is already open.
) else (
  echo Opening MetaTrader.
  powershell -NoProfile -Command "Start-Process -FilePath $env:ZEUS3_MT5_TERMINAL_PATH"
  powershell -NoProfile -Command "$ok=$false; foreach($i in 1..40){ if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { $ok=$true; break }; Start-Sleep 1 }; if($ok){ exit 0 } else { exit 1 }"
  if errorlevel 1 goto nomt5
  echo MetaTrader is open.
)
echo Waiting for MetaTrader to finish opening.
timeout /t 15 /nobreak >nul
set "PYTHONPATH=%CD%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
echo Starting ZEUS. Leave the ZEUS Server window open.
echo The page answers after MetaTrader is ready. This can take a minute.
start "ZEUS Server" /D "%CD%" "%PY%" -u -m zeus3.v19.web
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..75){ try { $r=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8783/' -TimeoutSec 2; if($r.StatusCode -lt 500){ $ok=$true; break } } catch {} ; Start-Sleep -Seconds 1 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 goto serve_fail
if exist "%CD%\zeus_desktop.py" (
  "%PY%" "%CD%\zeus_desktop.py"
) else (
  echo Open http://127.0.0.1:8783/v19/private
)
echo.
echo The window has closed. ZEUS Server is still running.
echo Close the window titled ZEUS Server when you want it to stop.
pause
exit /b 0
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
echo MetaTrader did not open. ZEUS_TERMINAL_PATH.txt in the ZEUS folder has the saved path.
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
echo The server did not answer yet. Leave the window titled ZEUS Server open and read the last line in it.
echo If that line shows the V1.9 URL, open http://127.0.0.1:8783/v19/private
pause
exit /b 1
