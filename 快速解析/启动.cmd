@echo off
chcp 65001 >nul
title 快速解析
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 (
    echo.
    echo   [!] 未找到 Python，请先安装 Python 3.10+ 并勾选 Add Python to PATH
    echo.
    pause
    exit /b 1
)

start "" pythonw "src\一键解析.pyw"
exit /b 0
