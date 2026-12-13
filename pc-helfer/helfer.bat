@echo off
cd /d "%~dp0"
set PY=..\..\Kirchenbuecher\.venv\Scripts\python.exe
if exist .venv\Scripts\python.exe set PY=.venv\Scripts\python.exe
"%PY%" helfer.py
pause
