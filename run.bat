@echo off
cd /d "%~dp0"
echo ============================================
echo   围棋 . 双 AI 对弈
echo   KataGo CUDA 模式，首次加载模型约 5 秒
echo ============================================
echo.
python server.py
echo.
echo 服务已停止，按任意键关闭窗口。
pause >nul
