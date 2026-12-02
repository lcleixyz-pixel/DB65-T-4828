@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在运行算法及光谱导入导出测试...
python tests\test_algorithms.py
if errorlevel 1 exit /b 1
python test_data_detection.py
if errorlevel 1 exit /b 1
pause
