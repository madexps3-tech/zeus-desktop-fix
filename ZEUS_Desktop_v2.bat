@echo off
setlocal EnableExtensions
title ZEUS Desktop v2
cd /d "%~dp0"
echo.
echo ZEUS Desktop v2. Latest source. Install, start, open the window.
echo Close ZEUS Server first if it is already open.
echo.

set "ROOT=C:\zeus working v5\ZEUS_RC11_WINDOWS_RETRY"
set "MT5=C:\Users\madex\OneDrive\Desktop\MetaTrader 5 - Copy\terminal64.exe"
set "DESK=http://127.0.0.1:8783/v19/signals"

if not exist "%ROOT%\runtime\python\python.exe" (
  echo ZEUS was not found at %ROOT%
  pause
  exit /b 2
)
if not exist "%MT5%" (
  echo MetaTrader 5 Copy was not found at %MT5%
  pause
  exit /b 2
)

set "PY=%ROOT%\runtime\python\python.exe"
set "STAGE=897edc29b50dabe5ec48cc6bea7b79d6c161eb13"
set "URL=https://github.com/madexps3-tech/zeus-desktop-fix/archive/%STAGE%.zip"
set "WORK=%TEMP%\zeus_latest_%STAGE%"

echo Using %ROOT%
echo Downloading 897edc2. A refused book clears the early chase. A swing fails on the structure only. A click uses the two-stop cap.
if exist "%WORK%" rmdir /s /q "%WORK%"
mkdir "%WORK%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%URL%' -OutFile '%WORK%\stage.zip'; exit 0 } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 (
  echo The download failed. Nothing was started.
  pause
  exit /b 1
)
echo Unpacking.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Force -Path '%WORK%\stage.zip' -DestinationPath '%WORK%'"
if errorlevel 1 (
  echo The zip did not unpack. Nothing was started.
  pause
  exit /b 1
)

set "SRC=%WORK%\zeus-desktop-fix-%STAGE%\zeus_stage0"
if not exist "%SRC%\install_stage0.py" (
  echo The stage folder was not in the zip. Nothing was started.
  echo Looked for %SRC%
  pause
  exit /b 1
)

echo Installing.
"%PY%" "%SRC%\install_stage0.py" "%ROOT%" "%SRC%"
if errorlevel 1 (
  echo The install did not check out. The backup was put back.
  pause
  exit /b 1
)
echo Installed.
echo.

echo Opening MetaTrader 5 Copy.
start "" "%MT5%"
timeout /t 8 /nobreak >nul

echo Starting the engine.
set "PYTHONPATH=%ROOT%\src"
set "ZEUS3_MT5_TERMINAL_PATH=%MT5%"
start "ZEUS Server" /D "%ROOT%" "%PY%" -u -m zeus3.v19.web --terminal-path "%MT5%"

echo Waiting for the desk.
set /a TRIES=0
:wait
set /a TRIES+=1
powershell -NoProfile -Command "try { (New-Object Net.Sockets.TcpClient).Connect('127.0.0.1',8783); exit 0 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 goto :up
if %TRIES% GEQ 30 (
  echo The desk did not answer. The ZEUS Server window has the reason.
  pause
  exit /b 1
)
timeout /t 1 /nobreak >nul
goto :wait

:up
echo Opening the ZEUS window.
start "ZEUS" /D "%ROOT%" "%PY%" -c "import webview; webview.create_window('ZEUS','%DESK%',width=1440,height=900,min_size=(1100,700)); webview.start()"

echo.
echo The header must read ZEUS 2026.12.31-stage9  MANAGER off.
echo This source is 897edc2. The scalp file does not send. The page risk is the one sender. An order is sent once and not moved.
echo Sierra has to be open on its own for the book lines.
echo.
pause
