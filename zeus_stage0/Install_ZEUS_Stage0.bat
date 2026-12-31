@echo off
setlocal EnableExtensions
title ZEUS stage 0
echo.
echo ZEUS stage 0. This folder is the new source. It is not copied onto itself.
echo The manager stays in shadow. No switch is turned on.
echo.

set "SRC=%~dp0"
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"
set "ROOT=%~1"
if "%ROOT%"=="" set "ROOT=%SRC%\.."
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not exist "%ROOT%\runtime\python\python.exe" (
  echo Pass the ZEUS folder. Example: Install_ZEUS_Stage0.bat C:\ZEUS
  echo This zip stays in its own folder. It does not unpack over src.
  pause
  exit /b 2
)
set "PY=%ROOT%\runtime\python\python.exe"
"%PY%" "%SRC%\install_stage0.py" "%ROOT%" "%SRC%"
if errorlevel 1 (
  echo The install did not check out. The backup was put back.
  pause
  exit /b 1
)
echo.
echo Installed. Close ZEUS Server, then open the desk.
echo The header reads the mode from MANAGER_MODE. It should say MANAGER shadow.
pause
