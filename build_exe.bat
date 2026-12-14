@echo off
setlocal EnableExtensions
title tail-snap build
cd /d "%~dp0"

set "PAUSE_AT_END=1"
if /I "%~1"=="--no-pause" set "PAUSE_AT_END=0"

echo.
echo   Building tail-snap.exe
echo   ---------------------
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [build] Creating .venv ...
    where py >nul 2>nul
    if errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    if errorlevel 1 goto :failed
)

call ".venv\Scripts\activate.bat"
if errorlevel 1 goto :failed

echo [build] Installing build dependencies ...
python -m pip install --disable-pip-version-check -r requirements-build.txt
if errorlevel 1 goto :failed

if not exist "assets\tail-snap.ico" (
    echo [build] Generating icons ...
    python tools\make_icons.py
    if errorlevel 1 goto :failed
)

echo [build] Running PyInstaller ...
python -m PyInstaller --noconfirm --clean tail-snap.spec
if errorlevel 1 goto :failed

if not exist "dist\tail-snap.exe" goto :failed

copy /Y "dist\tail-snap.exe" "tail-snap.exe" >nul
if exist "build" rmdir /s /q "build" 2>nul

echo.
echo [build] Done: %CD%\tail-snap.exe
for %%F in ("tail-snap.exe") do echo [build] Size: %%~zF bytes
echo [build] App log: %LOCALAPPDATA%\tail-snap\tail-snap.log
echo.
if "%PAUSE_AT_END%"=="1" pause
exit /b 0

:failed
echo.
echo [build] BUILD FAILED.
if "%PAUSE_AT_END%"=="1" pause
exit /b 1
