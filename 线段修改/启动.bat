@echo off
chcp 65001 >nul
cd /d "%~dp0src"
py -3 -c "import tkinter" >nul 2>nul
if errorlevel 1 goto fallback
start "" pyw -3 "%~dp0src\线段修改工具.pyw"
exit /b 0
:fallback
start "" pythonw "%~dp0src\线段修改工具.pyw"
exit /b 0