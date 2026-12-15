@echo off
title AI Exam ^& Office Guardian Launcher
cd /d "%~dp0"

echo ================================================================
echo    AI EXAM ^& OFFICE GUARDIAN - ENTERPRISE LAUNCHER
echo ================================================================
echo.

if exist ".venv\Scripts\python.exe" (
    echo [INFO] Starting Guardian using virtual environment...
    .venv\Scripts\python.exe run_project.py
) else if exist "venv\Scripts\python.exe" (
    echo [INFO] Starting Guardian using virtual environment...
    venv\Scripts\python.exe run_project.py
) else (
    echo [WARNING] Virtual environment not found in .\.venv\ or .\venv\
    echo [INFO] Falling back to system python...
    python run_project.py
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Application terminated with error code %ERRORLEVEL%.
    pause
)
