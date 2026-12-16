@echo off
REM Starts the IsoTech Dry Block Controller. First run creates a virtual environment.
cd /d "%~dp0"
if not exist .venv (
    echo Creating Python environment, first run only...
    py -3 -m venv .venv || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\python -m pip install -r requirements.txt
)
REM newer versions need extra packages (e.g. openpyxl for the block test): add them if missing
.venv\Scripts\python -c "import openpyxl" 2>nul || .venv\Scripts\python -m pip install -r requirements.txt
start "" .venv\Scripts\pythonw -m isotech_dryblock %*
