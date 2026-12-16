@echo off
chcp 65001 >nul
title 简记 · 一键启动
cd /d "%~dp0"

echo ==============================================
echo   简记 一键启动
echo   单服务: http://localhost:8008
echo ==============================================
echo.

REM 检查 Python 环境
if not exist "backend\.venv\Scripts\python.exe" (
    echo [错误] 未找到 backend\.venv（虚拟环境），请先执行：
    echo        cd backend ^&^& uv venv .venv ^&^& uv pip install -r requirements.txt
    pause
    exit /b 1
)

REM 端口占用检查加 LISTENING 过滤：TIME_WAIT（Windows 约 4 分钟）
REM 也占着 :8008 字样，不过滤会误判「已在运行」而跳过启动（2026-09-21 审计 Low）
netstat -ano | findstr "LISTENING" | findstr ":8008 " >nul 2>&1
if not errorlevel 1 (
    echo [提示] 8008 端口已在监听，简记可能已在运行
) else (
    REM M1b 单服务：main.py（uvicorn）同进程出页面、出 API、读写 SQLite。
    REM no-cache/CSP/静态根写死等职责已并入 main.py 中间件与挂载。
    backend\.venv\Scripts\python.exe watchdog.py
    echo [OK] 已请求启动简记 :8008
)

echo.
echo 2 秒后自动打开浏览器...
timeout /t 2 /nobreak >nul
start http://localhost:8008
echo.
echo 停止服务：运行「停止简记.bat」。本窗口可以关闭。
pause
