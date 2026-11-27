@echo off
cd /d "%~dp0.."
setlocal
set "HORNO_PYTHON=version_7\.venv\Scripts\python.exe"
if not exist "%HORNO_PYTHON%" set "HORNO_PYTHON=version_6\.venv\Scripts\python.exe"
"%HORNO_PYTHON%" version_7\pc\main.py
pause
