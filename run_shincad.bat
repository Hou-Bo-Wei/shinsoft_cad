@echo off
rem Starts ShinCAD from source. This console stays open to show error messages.
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
"%~dp0.venv\Scripts\python.exe" -m shincad %*
if errorlevel 1 pause
