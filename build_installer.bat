@echo off
REM Builds dist\IsoTechDryblock-Setup-<version>.exe, the Windows installer.
REM Needs Python 3.10+ and Inno Setup 6 (https://jrsoftware.org/isdl.php) on THIS PC.
setlocal
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install it from https://www.python.org/downloads/windows/
    pause
    exit /b 1
)
set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" (
    echo Inno Setup 6 was not found. Install it from https://jrsoftware.org/isdl.php
    pause
    exit /b 1
)
if not exist .buildenv (
    echo Creating build environment...
    %PY% -m venv .buildenv || goto :fail
)
.buildenv\Scripts\python -m pip install --upgrade pip || goto :fail
.buildenv\Scripts\python -m pip install -r requirements.txt pyinstaller || goto :fail
.buildenv\Scripts\python -m PyInstaller --noconfirm --distpath dist\app IsoTechDryblock-installer.spec || goto :fail
for /f %%v in ('.buildenv\Scripts\python -c "import isotech_dryblock as m; print(m.__version__)"') do set VER=%%v
"%ISCC%" /DMyAppVersion=%VER% installer\IsoTechDryblock.iss || goto :fail
echo.
echo Done:  %CD%\dist\IsoTechDryblock-Setup-%VER%.exe
explorer dist
pause
exit /b 0
:fail
echo.
echo Build failed - scroll up for the error.
pause
exit /b 1
