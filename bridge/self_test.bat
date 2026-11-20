@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" signal_bridge.py --self-test
pause
