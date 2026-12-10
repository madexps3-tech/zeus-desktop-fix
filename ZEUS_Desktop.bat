@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "PY=%CD%\runtime\python\python.exe"
if not exist "%PY%" (
  echo This copy is not in the ZEUS folder. Looking for it...
  set "ROOT="
  for /f "delims=" %%F in ('dir /s /b "%USERPROFILE%\python.exe" 2^>nul') do (
    echo %%F | findstr /i "runtime\\python\\python.exe" >nul && set "ROOT=%%~dpF"
  )
  if not defined ROOT (
    echo.
    echo Put this file in the folder that contains the runtime folder.
    pause
    exit /b 2
  )
  cd /d "!ROOT!\..\.."
  set "PY=!CD!\runtime\python\python.exe"
)
if not exist "%PY%" (
  echo The ZEUS folder was found but its Python is missing.
  echo Folder: %CD%
  pause
  exit /b 2
)
echo Starting ZEUS from %CD%
echo Writing the amended files.
set "BASE=https://raw.githubusercontent.com/madexps3-tech/zeus-desktop-fix/desk-30min"
if not exist "%CD%\src\zeus3\v19" mkdir "%CD%\src\zeus3\v19"
if not exist "%CD%\src\zeus3\chart" mkdir "%CD%\src\zeus3\chart"
powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/src/zeus3/v19/private_book.py' -OutFile '%CD%\src\zeus3\v19\private_book.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/src/zeus3/v19/signals_engine.py' -OutFile '%CD%\src\zeus3\v19\signals_engine.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/src/zeus3/v19/signals_page.py' -OutFile '%CD%\src\zeus3\v19\signals_page.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/src/zeus3/v19/desk_rules.py' -OutFile '%CD%\src\zeus3\v19\desk_rules.py'; Invoke-WebRequest -UseBasicParsing -Uri '%BASE%/src/zeus3/chart/runtime.py' -OutFile '%CD%\src\zeus3\chart\runtime.py'"
if errorlevel 1 goto fail
set "PYTHONPATH=%CD%\src"
"%PY%" -c "import ast; ast.parse(open(r'%CD%\src\zeus3\v19\private_book.py', encoding='utf-8').read()); ast.parse(open(r'%CD%\src\zeus3\v19\desk_rules.py', encoding='utf-8').read()); ast.parse(open(r'%CD%\src\zeus3\chart\runtime.py', encoding='utf-8').read()); print('Amended files ok')"
if errorlevel 1 goto fail
echo Leave MetaTrader logged in.
echo Closing any stuck ZEUS loader.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*zeus3.v19.web*' -or $_.ExecutablePath -like '*runtime\python*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
echo Opening the ZEUS window.
"%PY%" -c "import webview" >nul 2>&1
if errorlevel 1 (
  echo Installing the window toolkit.
  "%PY%" -m pip install pywebview
  if errorlevel 1 goto fail
)
set "PYTHONPATH=%CD%\src"
set "ZEUS_URL=http://127.0.0.1:8783/v19/private"
start "ZEUS Server" /D "%CD%" /MIN "%PY%" -u -m zeus3.v19.web
if exist "%CD%\zeus_desktop.py" (
  "%PY%" "%CD%\zeus_desktop.py"
) else (
  echo The server is starting. Open http://127.0.0.1:8783/v19/private
  pause
)
echo.
echo The window has closed. Orders continue until you close the window titled ZEUS Server.
pause
exit /b 0
:fail
echo.
echo The amended files were not written. Send me this window.
pause
exit /b 1
