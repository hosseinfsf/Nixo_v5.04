@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_EXE=C:\Users\Behnam\AppData\Local\Programs\Python\Python312\python.exe"

if not exist "%PYTHON_EXE%" (
    echo ERROR: Python 3.12 was not found.
    pause
    exit /b 1
)

"%PYTHON_EXE%" --version
"%PYTHON_EXE%" "%~dp0nixo_ai_bridge.py"

if errorlevel 1 (
    echo.
    echo Nixo AI Bridge stopped. Check the log and .env.local
    pause
)

endlocal
