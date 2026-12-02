@echo off
chcp 65001 >nul
cd /d "%~dp0"
if "%~1"=="" (
    python analyze_data_files.py --help
) else (
    python analyze_data_files.py %*
)
pause
