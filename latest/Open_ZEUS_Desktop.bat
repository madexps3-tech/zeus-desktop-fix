@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ZEUS
echo.
echo ZEUS. This file copies the page and the book, then opens the signals page.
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
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/f7b20d8b64cdc4c83d5f5f9ef590f11a957c57c6/latest"
set "ALT=https://cdn.jsdelivr.net/gh/madexps3-tech/zeus-desktop-fix@f7b20d8b64cdc4c83d5f5f9ef590f11a957c57c6/latest"
set "PY=%CD%\runtime\python\python.exe"
set "PYTHONPATH=%CD%\src"
echo Copying the page.
call :get desk_rules.py "%CD%\src\zeus3\v19\desk_rules.py"
if errorlevel 1 goto downfail
call :get book_amend.py "%CD%\src\zeus3\v19\book_amend.py"
if errorlevel 1 goto downfail
call :get signals_engine.py "%CD%\src\zeus3\v19\signals_engine.py"
if errorlevel 1 goto downfail
call :get signals_page.py "%CD%\src\zeus3\v19\signals_page.py"
if errorlevel 1 goto downfail
call :get mbo_book.py "%CD%\src\gold_shadow\mbo_book.py"
if errorlevel 1 goto downfail
call :get hunt.py "%CD%\src\gold_shadow\hunt.py"
if errorlevel 1 goto downfail
call :get open_zeus_page.py "%CD%\open_zeus_page.py"
if errorlevel 1 goto downfail
echo Checking the page.
"%PY%" -c "import ast, pathlib; root=pathlib.Path(r'%CD%'); files=[root/'src'/'zeus3'/'v19'/'desk_rules.py', root/'src'/'zeus3'/'v19'/'book_amend.py', root/'src'/'zeus3'/'v19'/'signals_engine.py', root/'src'/'zeus3'/'v19'/'signals_page.py', root/'src'/'gold_shadow'/'mbo_book.py', root/'src'/'gold_shadow'/'hunt.py']; [ast.parse(p.read_text(encoding='utf-8')) for p in files]; book=(root/'src'/'gold_shadow'/'mbo_book.py').read_text(encoding='utf-8'); engine=(root/'src'/'zeus3'/'v19'/'signals_engine.py').read_text(encoding='utf-8'); assert 'def latch' in book; assert 'def _keep_first' in engine; print('Page ok')"
if errorlevel 1 goto badpages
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
timeout /t 12 /nobreak >nul
:mt5ready
echo Using the MetaTrader that is open. Any broker.
echo Stopping the old ZEUS window so the book file loads.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
echo Starting ZEUS. Leave the ZEUS Server window open.
start "ZEUS Server" /D "%CD%" "%PY%" -u -m zeus3.v19.web
echo Waiting for the server, then opening the signals page.
"%PY%" "%CD%\open_zeus_page.py"
if errorlevel 1 goto serve_fail
echo.
echo The signals page is open. Leave the window titled ZEUS Server open.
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
:nomt5
echo.
echo MetaTrader is not open, and there is no saved path.
echo Open the broker you want, then double-click this file again.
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
:serve_fail
echo.
echo The page did not open. The window titled ZEUS Server has the reason.
echo The address is http://127.0.0.1:8783/v19/signals
pause
exit /b 1
