@echo off
REM Script to run rename_app.py

REM Change directory to the script location (adjust if needed)
cd /d "%~dp0"

REM Run the Python script with python command
python rename_app.py

REM Pause to see any output or errors before exiting
pause
