@echo off
rem Move to the folder containing this batch script
cd /d "%~dp0"

echo Launching Photo Locator GUI...
echo.

if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe gui.py
) else (
    python gui.py
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo An error occurred while launching Photo Locator.
    echo Make sure dependencies are installed (run: pip install -r requirements.txt)
    echo.
    pause
)
