@echo off
REM Builds dist\IsoTechDryblock.exe - a single file that runs on any Windows 10/11 PC
REM without Python. Needs Python 3.10+ on THIS PC only while building.
setlocal
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul
if errorlevel 1 (
    echo.
    echo Python was not found. Install it from https://www.python.org/downloads/windows/
    echo and tick "Add python.exe to PATH", then run this again.
    pause
    exit /b 1
)
if not exist .buildenv (
    echo Creating build environment...
    %PY% -m venv .buildenv || goto :fail
)
.buildenv\Scripts\python -m pip install --upgrade pip || goto :fail
.buildenv\Scripts\python -m pip install -r requirements.txt pyinstaller || goto :fail
.buildenv\Scripts\python -m PyInstaller --noconfirm IsoTechDryblock.spec || goto :fail
echo.
echo Done:  %CD%\dist\IsoTechDryblock.exe
echo Copy that one file anywhere and double-click it.
explorer dist
pause
exit /b 0
:fail
echo.
echo Build failed - scroll up for the error.
pause
exit /b 1
