@echo off
setlocal EnableExtensions
title ZEUS stage 0 rollback
echo.
echo Puts the newest stage 0 backup back into the ZEUS folder.
echo.

set "SRC=%~dp0"
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"
set "ROOT=%~1"
if "%ROOT%"=="" set "ROOT=%SRC%\.."
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not exist "%ROOT%\runtime\python\python.exe" (
  echo Pass the ZEUS folder. Example: Rollback_ZEUS_Stage0.bat C:\ZEUS
  pause
  exit /b 2
)
"%ROOT%\runtime\python\python.exe" "%SRC%\install_stage0.py" --rollback "%ROOT%"
if errorlevel 1 (
  echo The rollback did not finish.
  pause
  exit /b 1
)
echo Rolled back.
pause
