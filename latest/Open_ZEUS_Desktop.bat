@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This file copies the page, then opens the window.
echo It uses the MetaTrader that is already open, on any broker.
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
if not exist "%CD%\src\gold_shadow" mkdir "%CD%\src\gold_shadow"
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/27a4d925b3739f0d5502ffc4d10310f7500389fb/latest"
set "ALT=https://cdn.jsdelivr.net/gh/madexps3-tech/zeus-desktop-fix@27a4d925b3739f0d5502ffc4d10310f7500389fb/latest"
set "PY=%CD%\runtime\python\python.exe"
set "PYTHONPATH=%CD%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
echo Copying the desk. A switch stays where you put it.
call :get desk_rules.py "%CD%\src\zeus3\v19\desk_rules.py"
if errorlevel 1 goto downfail
call :get book_amend.py "%CD%\src\zeus3\v19\book_amend.py"
if errorlevel 1 goto downfail
call :get signals_engine.py "%CD%\src\zeus3\v19\signals_engine.py"
if errorlevel 1 goto downfail
call :get signals_page.py "%CD%\src\zeus3\v19\signals_page.py"
if errorlevel 1 goto downfail
call :get web.py "%CD%\src\zeus3\v19\web.py"
if errorlevel 1 goto downfail
call :get mbo_book.py "%CD%\src\gold_shadow\mbo_book.py"
if errorlevel 1 goto downfail
call :get hunt.py "%CD%\src\gold_shadow\hunt.py"
if errorlevel 1 goto downfail
call :get telegram_alert.py "%CD%\src\zeus3\v19\telegram_alert.py"
if errorlevel 1 goto downfail
call :get private_book.py "%CD%\src\zeus3\v19\private_book.py"
if errorlevel 1 goto downfail
call :get manager_book.py "%CD%\src\zeus3\v19\manager_book.py"
if errorlevel 1 goto downfail
call :get zeus_desktop.py "%CD%\zeus_desktop.py"
if errorlevel 1 goto downfail
call :get ZeusMboFlags.cpp "%CD%\ZeusMboFlags.cpp"
if errorlevel 1 goto downfail
echo Checking the page.
"%PY%" -c "import ast, pathlib; root=pathlib.Path(r'%CD%'); files=[root/'src'/'zeus3'/'v19'/'desk_rules.py', root/'src'/'zeus3'/'v19'/'signals_engine.py', root/'src'/'zeus3'/'v19'/'signals_page.py', root/'src'/'zeus3'/'v19'/'web.py', root/'src'/'zeus3'/'v19'/'private_book.py', root/'src'/'zeus3'/'v19'/'manager_book.py', root/'src'/'gold_shadow'/'mbo_book.py']; [ast.parse(p.read_text(encoding='utf-8')) for p in files]; engine=(root/'src'/'zeus3'/'v19'/'signals_engine.py').read_text(encoding='utf-8'); page=(root/'src'/'zeus3'/'v19'/'signals_page.py').read_text(encoding='utf-8'); web=(root/'src'/'zeus3'/'v19'/'web.py').read_text(encoding='utf-8'); book=(root/'src'/'zeus3'/'v19'/'private_book.py').read_text(encoding='utf-8'); mgr=(root/'src'/'zeus3'/'v19'/'manager_book.py').read_text(encoding='utf-8'); assert 'The stop is inside $50' in engine; assert 'def _switch_pass' in page; assert '/v19/manager' in web; assert 'BITCOIN' in book and '50.0, 50.0' in book; assert 'def tend' in mgr; assert '_HostBook' in mgr; assert '_switch_adopt' in page; assert '_switch_adds' in page; assert 'The thick price printed' in mgr; print('Page ok')"
if errorlevel 1 goto badpages
echo.
if exist "%CD%\zeus_probe.py" (
  echo Finding MetaTrader.
  "%PY%" "%CD%\zeus_probe.py"
)
if not exist "%CD%\ZEUS_TERMINAL_PATH.txt" goto nomt5
set /p ZEUS3_MT5_TERMINAL_PATH=<"%CD%\ZEUS_TERMINAL_PATH.txt"
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\") { exit 0 } else { exit 1 }"
if not errorlevel 1 goto mt5ready
echo Opening MetaTrader.
powershell -NoProfile -Command "Start-Process -FilePath $env:ZEUS3_MT5_TERMINAL_PATH"
timeout /t 12 /nobreak >nul
:mt5ready
echo Restarting ZEUS so this page is the one that runs.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
echo Starting ZEUS. Leave the ZEUS Server window open.
start "ZEUS Server" /D "%CD%" "%PY%" -u -m zeus3.v19.web
if not exist "%CD%\zeus_desktop.py" goto nodesktop
echo Opening the ZEUS window.
"%PY%" "%CD%\zeus_desktop.py"
echo.
echo The window has closed. ZEUS Server is still running.
echo Close the window titled ZEUS Server when you want it to stop.
pause
exit /b 0
:get
set "NAME=%~1"
set "DEST=%~2"
curl.exe -fsSL --retry 2 -o "%DEST%" "%BASE%/%NAME%"
if not errorlevel 1 exit /b 0
echo First link failed for %NAME%. Trying the other link.
curl.exe -fsSL --retry 2 -o "%DEST%" "%ALT%/%NAME%"
if not errorlevel 1 exit /b 0
echo Could not copy %NAME%
exit /b 1
:nodesktop
echo zeus_desktop.py is not in the ZEUS folder. That file is the window.
pause
exit /b 1
:nomt5
echo.
echo MetaTrader is not open, and there is no saved path.
pause
exit /b 1
:downfail
echo.
echo A file did not copy. Leave this window open.
pause
exit /b 2
:badpages
echo.
echo The copied page is not the new one. The server was not started.
pause
exit /b 2
