@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PYTHON_CMD="
if exist "%~dp0.venv\Lib\site-packages\PIL\__init__.py" set "PYTHON_CMD=%~dp0.venv\Scripts\python.exe"
if not defined PYTHON_CMD if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" set "PYTHON_CMD=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not defined PYTHON_CMD where py >nul 2>nul && set "PYTHON_CMD=py -3"
if not defined PYTHON_CMD where python >nul 2>nul && set "PYTHON_CMD=python"

if not defined PYTHON_CMD (
  echo.
  echo [启动失败] 没有找到 Python。
  echo 请先安装 Python 3.12，安装时勾选 "Add Python to PATH"。
  echo.
  pause
  exit /b 1
)

rem 先检查依赖，缺库时给出明确提示，避免窗口一闪而过看不出原因
%PYTHON_CMD% -c "import docx, PIL" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [启动失败] 缺少依赖库 python-docx 或 Pillow。
  echo 请先双击运行「安装依赖.bat」，装完再启动题库。
  echo.
  pause
  exit /b 1
)

%PYTHON_CMD% app.py --port 8766
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if "%EXIT_CODE%"=="2" goto :already_running
if not "%EXIT_CODE%"=="0" goto :failed
echo [已退出] 题库服务已停止。
goto :end

:already_running
echo [已在运行] 题库已经在跑了，没有重复启动。
echo 浏览器若没有自动打开，请手动访问：http://127.0.0.1:8766
echo 想彻底重启：先关掉原来那个黑色命令行窗口，再双击本文件。
goto :end

:failed
echo [启动失败] 退出码 %EXIT_CODE%，请把上面的报错信息发给开发人员。

:end
echo.
pause
