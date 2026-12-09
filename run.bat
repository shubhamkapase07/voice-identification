@echo off
REM Start the voice attendance server on Windows.
cd /d "%~dp0"

if not exist .venv (
  echo Creating virtualenv and installing dependencies. This takes a few minutes...
  python -m venv .venv
  if errorlevel 1 (
    echo.
    echo ERROR: Could not create the virtualenv. Is Python 3.9+ installed and on PATH?
    echo Download it from https://www.python.org/downloads/ and tick "Add Python to PATH".
    pause
    exit /b 1
  )
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\pip.exe install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo ERROR: Dependency install failed. See the messages above.
    pause
    exit /b 1
  )
)

if "%PORT%"=="" set PORT=8000
echo.
echo Voice Attendance running at http://127.0.0.1:%PORT%
echo Press Ctrl+C to stop.
echo.
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port %PORT%
pause
