@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    echo The project virtual environment is missing. Follow the setup in README.md.
    popd
    pause
    exit /b 1
)

if "%~1"=="" (
    ".venv\Scripts\python.exe" -X utf8 main.py --import-capcut
) else (
    ".venv\Scripts\python.exe" -X utf8 main.py --import-capcut "%~1"
)
set "IMPORT_EXIT=%ERRORLEVEL%"
popd
if not "%IMPORT_EXIT%"=="0" pause
exit /b %IMPORT_EXIT%
