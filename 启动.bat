@echo off
chcp 936 >nul
cd /d "%~dp0src"

py -3 -c "import tkinter" >nul 2>&1
if errorlevel 1 (
  echo [错误] 未找到可用的 Python 3，或该 Python 缺 tcl/tk。
  echo 请安装 Python 3.10 及以上版本，安装时勾选 tcl/tk。
  pause
  exit /b 1
)

start "" pyw -3 "%~dp0src\模板处理工具.pyw"