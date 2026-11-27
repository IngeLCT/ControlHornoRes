@echo off
"%~dp0.venv_registro\Scripts\python.exe" "%~dp0registrar_temperaturas.py" %*
if errorlevel 1 pause
