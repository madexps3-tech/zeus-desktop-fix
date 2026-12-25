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
      set "ROOT=!PYDIR!..\.."
    )
  )
)
if defined ROOT if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not exist "%ROOT%\runtime\python\python.exe" (
  echo.
  echo Could not find the ZEUS folder.
  echo Put DESKTOP_ZEUS.bat in the folder that contains the runtime folder, then double-click it again.
  pause
  exit /b 2
)
cd /d "%ROOT%"
echo ZEUS folder: %CD%
if not exist "%CD%\src\zeus3\v19" mkdir "%CD%\src\zeus3\v19"
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/cbe05521b2fad695d538d853bf41d7562a98c421/amend"
set "ALT=https://cdn.jsdelivr.net/gh/madexps3-tech/zeus-desktop-fix@cbe05521b2fad695d538d853bf41d7562a98c421/amend"
echo Copy cbe0552. Responsive and extreme bank after one stop. Unfinished is still held. This does not turn the bot on.
echo Copying the pages.
call :get private_book.py
if errorlevel 1 goto downfail
call :get desk_rules.py
if errorlevel 1 goto downfail
call :get signals_engine.py
if errorlevel 1 goto downfail
call :get gold_bot.py
if errorlevel 1 goto downfail
call :get signals_page.py
if errorlevel 1 goto downfail
call :get state_tape.py
if errorlevel 1 goto downfail
call :get web.py
if errorlevel 1 goto downfail
call :get book_amend.py
if errorlevel 1 goto downfail
if not exist "%CD%\src\zeus3\broker" mkdir "%CD%\src\zeus3\broker"
curl.exe -fsSL --retry 2 -o "%CD%\src\zeus3\broker\worker_process.py" "%BASE%/worker_process.py"
if errorlevel 1 curl.exe -fsSL --retry 2 -o "%CD%\src\zeus3\broker\worker_process.py" "%ALT%/worker_process.py"
if errorlevel 1 goto downfail
echo Pages copied.
echo Checking the pages.
"%ROOT%\runtime\python\python.exe" -c "import ast, pathlib; root=pathlib.Path(r'%CD%')/'src'/'zeus3'/'v19'; names=['private_book.py','desk_rules.py','signals_engine.py','gold_bot.py','signals_page.py','state_tape.py','web.py','book_amend.py']; [ast.parse((root/name).read_text(encoding='utf-8')) for name in names]; text=(root/'state_tape.py').read_text(encoding='utf-8'); assert '_structure_level' in text and 'both book clocks have flipped' in text; web=(root/'web.py').read_text(encoding='utf-8'); assert '/v19/state' in web and '/api/v19/signals/positions' in web; eng=(root/'signals_engine.py').read_text(encoding='utf-8'); assert 'gold_scalp' in eng and 'gold wall scalp only' in eng; page=(root/'signals_page.py').read_text(encoding='utf-8'); assert 'seen[text]=1' in page and 'the click sends the row on the screen' in page and 'the book says no' not in page and 'remember_extreme_guard' in page; book=(root/'private_book.py').read_text(encoding='utf-8'); assert 'extreme_buffer_stop' in book and 'quick_bank_due' in book and 'banked. One stop.' in book; worker=(root.parent/'broker'/'worker_process.py').read_text(encoding='utf-8'); assert '10009, 10010, 10008' in worker; assert 'link.send' not in (root/'gold_bot.py').read_text(encoding='utf-8'); print('Pages ok')"
if errorlevel 1 goto badpages
echo Stopping the old server so the new pages load.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
set "PYTHONPATH=%CD%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
set "PY=%CD%\runtime\python\python.exe"
if exist "%CD%\zeus_probe.py" (
  echo Finding MetaTrader.
  "%PY%" "%CD%\zeus_probe.py"
)
if not exist "%CD%\ZEUS_TERMINAL_PATH.txt" goto nomt5
set /p ZEUS3_MT5_TERMINAL_PATH=<"%CD%\ZEUS_TERMINAL_PATH.txt"
echo Opening MetaTrader.
powershell -NoProfile -Command "if (-not (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\")) { Start-Process -FilePath $env:ZEUS3_MT5_TERMINAL_PATH }"
echo Waiting for MetaTrader.
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..25){ if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { $ok=$true; break }; Start-Sleep 1 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 goto nomt5
echo MetaTrader is open.
echo Starting the server in its own window. Leave that window open.
start "ZEUS Server" /D "%CD%" cmd /k ""%PY%" -u -m zeus3.v19.web"
echo Waiting up to 20 seconds.
powershell -NoProfile -Command "$ok=$false; foreach($i in 1..20){ try { $r=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8783/' -TimeoutSec 2; if($r.StatusCode -lt 500){ $ok=$true; break } } catch {} ; Start-Sleep -Seconds 1 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 goto serve_fail
echo Server answered. Opening ZEUS.
if exist "%CD%\zeus_desktop.py" (
  "%PY%" "%CD%\zeus_desktop.py"
) else (
  echo Open http://127.0.0.1:8783/v19/private
)
echo.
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
echo %BASE%/%NAME%
echo %ALT%/%NAME%
exit /b 1
:nomt5
echo.
echo MetaTrader did not open. The saved path is ZEUS_TERMINAL_PATH.txt in the ZEUS folder.
echo Leave this window open.
pause
exit /b 1
:downfail
echo.
echo The pages did not copy. Leave this window open.
pause
exit /b 2
:badpages
echo.
echo A page did not read. The server was not restarted. Leave this window open.
pause
exit /b 2
:serve_fail
echo.
echo The server did not answer. The other window is titled ZEUS Server.
echo That window has the reason. Leave both windows open.
pause
exit /b 1
