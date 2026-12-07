@echo off
setlocal
pushd "%~dp0.." || exit /b 1
if not exist ".venv\Scripts\harness.exe" (
    echo Set up this checkout with uv sync --locked before opening Harness.
    pause
    exit /b 1
)
".venv\Scripts\harness.exe" desktop
set "harness_status=%errorlevel%"
if not "%harness_status%"=="0" pause
popd
exit /b %harness_status%
