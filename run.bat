@echo off
REM Starts the IsoTech Dry Block Controller. First run creates a virtual environment.
cd /d "%~dp0"
if not exist .venv (
    echo Creating Python environment, first run only...
    py -3 -m venv .venv || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\python -m pip install -r requirements.txt
)
start "" .venv\Scripts\pythonw -m isotech_dryblock %*
