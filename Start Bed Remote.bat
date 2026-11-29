@echo off
rem Starts Bed Remote in the system tray (no console window).
rem For the old console version instead, run:  python remote.py
start "" pythonw "%~dp0tray.pyw"
