@echo off
chcp 65001 >nul
title 简记 · 停止服务

echo 正在停止简记服务...
taskkill /FI "WINDOWTITLE eq 简记-*" /F >nul 2>&1

REM 兜底：按当前唯一服务端口清理残留进程。
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8008 " ^| findstr "LISTENING"') do taskkill /PID %%p /F >nul 2>&1

echo 已停止（单服务 :8008）
pause
