@echo off
setlocal DisableDelayedExpansion
rem Only run interpreters located on PATH, never an executable from the ZIP.
set "launcher="
set "flags="
for %%I in (py.exe) do set "launcher=%%~$PATH:I"
if defined launcher (
    "%launcher%" -3 -I -S -B -c "import sys;sys.exit(sys.version_info < (3,11))" >nul 2>nul
    if not errorlevel 1 (
        set "flags=-3"
        goto run
    )
)
for %%I in (python.exe) do set "launcher=%%~$PATH:I"
if not defined launcher goto missing
"%launcher%" -I -S -B -c "import sys;sys.exit(sys.version_info < (3,11))" >nul 2>nul
if errorlevel 1 goto missing
:run
"%launcher%" %flags% -I -S -B -X utf8 "%~dp0verify_runtime.py" %1 %2
exit /b %errorlevel%
:missing
echo Python 3.11+ is required. Install Python with the launcher or Add Python to PATH.
echo https://www.python.org/downloads/windows/
echo Open a new terminal and check: py -3 --version or python --version
exit /b 2
