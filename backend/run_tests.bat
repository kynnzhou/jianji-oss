@echo off
chcp 65001 >nul
rem 简记全量测试入口（零依赖）：后端 unittest
cd /d %~dp0
echo [1/1] 后端 API 测试（unittest）
.venv\Scripts\python -m unittest tests.test_api -v
if errorlevel 1 goto :fail
echo.
echo ===== 全部通过 =====
pause
exit /b 0
:fail
echo.
echo ===== 存在失败，见上方输出 =====
pause
exit /b 1
