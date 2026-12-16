@echo off
chcp 65001 >nul
title 简记 · 一键重启
cd /d "%~dp0"

echo ==============================================
echo   简记 一键重启
echo   单服务: :8008（静态 + API + SQLite 同进程）
echo ==============================================
echo.

REM ---- 环境自检 ----
if not exist "backend\.venv\Scripts\python.exe" (
    echo [错误] 未找到 backend\.venv（虚拟环境），请先执行：
    echo        cd backend ^&^& uv venv .venv ^&^& uv pip install -r requirements.txt
    pause
    exit /b 1
)

REM ---- CSS 守门自查（第十二轮 2026-09-22：第九轮 @supports 被未闭合花括号吞掉的事故防复发）----
REM 放在停服之前：检查不过直接中止，线上服务不受影响。规则见 tools\check-css.mjs 头注释。
node tools\check-css.mjs
if errorlevel 1 (
    echo [错误] CSS 自查未通过，已中止重启（服务未做任何变更）
    pause
    exit /b 1
)

echo [1/3] 停止现有服务...
taskkill /FI "WINDOWTITLE eq 简记-前端*" /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq 简记-同步桥*" /F >nul 2>&1

REM 兜底：按当前唯一服务端口清理残留进程。
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8008 " ^| findstr "LISTENING"') do taskkill /PID %%p /F >nul 2>&1
timeout /t 2 /nobreak >nul

echo [2/3] 启动服务...
REM M1b 单服务：uvicorn(main.py) 同进程出页面、出 API、读写 SQLite；监听端口取 config.yaml port
backend\.venv\Scripts\python.exe watchdog.py

echo [3/3] 验证服务...
REM Python 3.14 + 首次导入依赖在部分机器上会超过 3 秒；过早探测会把正常启动误报为 HTTP 000。
timeout /t 8 /nobreak >nul

set CODE8=000
for /f %%c in ('curl -s -o nul -w "%%{http_code}" -m 5 http://127.0.0.1:8008/') do set CODE8=%%c
if "%CODE8%"=="200" (
    echo   [OK] 页面 :8008  HTTP %CODE8%
) else (
    echo   [!!] 页面 :8008  异常 HTTP %CODE8%
)

set CODE9=000
REM 健康检查走 /api/health（无鉴权）；M1b 后与页面同端口同源
for /f %%c in ('curl -s -o nul -w "%%{http_code}" -m 5 http://127.0.0.1:8008/api/health') do set CODE9=%%c
if "%CODE9%"=="200" (
    echo   [OK] API /api/health  HTTP %CODE9%
) else (
    echo   [!!] API /api/health  异常 HTTP %CODE9%
)

REM 回归守卫：确认敏感文件没有被静态服务暴露（期望 404）
set LEAK=000
for /f %%c in ('curl -s -o nul -w "%%{http_code}" -m 5 http://127.0.0.1:8008/backend/data.db') do set LEAK=%%c
if "%LEAK%"=="404" (
    echo   [OK] data.db 未暴露  HTTP %LEAK%
) else (
    echo   [!!] 警告：data.db 仍可通过 :8008 访问  HTTP %LEAK%  ^<-- 检查 main.py 静态挂载目录是否被改成项目根
)

echo.
echo 重启完成。浏览器访问 http://localhost:8008
pause
