@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python。请先安装 Python 3.12，安装时勾选 Add Python to PATH。
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
if errorlevel 1 goto :error

echo 正在安装题库所需的免费开源组件...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error

echo.
echo 安装完成。以后双击“启动题库.bat”即可。
pause
exit /b 0

:error
echo.
echo 安装失败。请把本窗口的错误信息发给开发人员。
pause
exit /b 1
