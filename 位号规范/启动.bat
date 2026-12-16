@echo off
chcp 65001 >nul
cd /d "%~dp0src"
py -3 -c "import tkinterdnd2" >nul 2>nul
if errorlevel 1 goto fallback
start "" pyw -3 "%~dp0src\norm_gui.pyw"
exit /b 0
:fallback
python -c "import tkinterdnd2" >nul 2>nul
if errorlevel 1 goto fail
start "" pythonw "%~dp0src\norm_gui.pyw"
exit /b 0
:fail
echo [错误] 未找到带 tkinterdnd2 的 Python 3
echo 请安装 Python 3.10+ 后执行:  pip install tkinterdnd2
pause
exit /b 1