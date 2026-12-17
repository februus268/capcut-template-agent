@echo off
setlocal DisableDelayedExpansion
set "CAPCUT_IMPORT_PATH=%~f1"
pushd "%~dp0..\.." || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    echo The project virtual environment is missing. Follow the setup in README.md.
    popd
    pause
    exit /b 1
)

if not defined CAPCUT_IMPORT_PATH (
    ".venv\Scripts\python.exe" -X utf8 main.py --import-capcut
) else (
    ".venv\Scripts\python.exe" -X utf8 main.py --import-capcut "%CAPCUT_IMPORT_PATH%"
)
set "IMPORT_EXIT=%ERRORLEVEL%"
popd
if not "%IMPORT_EXIT%"=="0" pause
exit /b %IMPORT_EXIT%
