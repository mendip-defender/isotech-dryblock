@echo off
REM Opens the app with two simulated dry blocks, no hardware needed.
cd /d "%~dp0"
call run.bat --sim --connect SIM-FASTCAL SIM-VENUS
