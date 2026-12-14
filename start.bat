@echo off
setlocal EnableExtensions
title tail-snap
cd /d "%~dp0"

echo.
echo   tail-snap - screenshot bridge for your phone
echo   -------------------------------------------
echo.

set "VENV_PY=.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [tail-snap] Creating .venv ...
    where py >nul 2>nul
    if errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    if errorlevel 1 goto :venv_failed
)

echo [tail-snap] Activating .venv ...
call ".venv\Scripts\activate.bat"
if errorlevel 1 goto :venv_failed

python -c "import flask, mss, PIL" >nul 2>nul
if errorlevel 1 (
    echo [tail-snap] Installing dependencies ...
    python -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto :pip_failed
)

set "TS_HOST="
set "TS_MOUNT="
where tailscale >nul 2>nul
if errorlevel 1 (
    echo [tail-snap] tailscale not found in PATH - skipping Tailscale Serve.
    goto :serve_ready
)

echo [tail-snap] Enabling Tailscale Serve at /tail-snap ...
tailscale serve --bg --set-path /tail-snap 5000
if not errorlevel 1 (
    set "TS_MOUNT=/tail-snap/"
    goto :serve_status
)

echo [tail-snap] The /tail-snap mount failed; trying the host root ...
tailscale serve --bg 5000
if errorlevel 1 (
    echo [tail-snap] WARNING: Tailscale Serve setup failed.
    echo [tail-snap] Enable MagicDNS + HTTPS in the Tailscale admin console.
    goto :serve_ready
)
set "TS_MOUNT=/"

:serve_status
echo [tail-snap] Tailscale Serve is active:
tailscale serve status
for /f "tokens=1 delims= " %%U in ('tailscale serve status 2^>nul ^| findstr /b /c:"https://"') do if not defined TS_HOST set "TS_HOST=%%U"

:serve_ready
set "TS_URL="
if defined TS_HOST set "TS_URL=%TS_HOST%%TS_MOUNT%"

echo.
if defined TS_URL (
    echo   Phone URL:  %TS_URL%
) else (
    echo   Phone URL:  run "tailscale serve status" to find it
)
echo   Local URL:  http://localhost:5000
echo.
echo [tail-snap] Starting server on 0.0.0.0:5000 ...
echo [tail-snap] Press Ctrl+C to stop.
echo.

python app.py
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [tail-snap] Server exited with code %EXIT_CODE%.
    pause
)

endlocal
exit /b %EXIT_CODE%

:venv_failed
echo.
echo [tail-snap] ERROR: Could not create or activate .venv.
echo Install Python 3 from https://www.python.org and try again.
pause
exit /b 1

:pip_failed
echo.
echo [tail-snap] ERROR: Could not install dependencies.
echo Check your internet connection and try again.
pause
exit /b 1
