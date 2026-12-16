@echo off
chcp 65001 >nul
setlocal
echo ===============================================================
echo   AURORA BANK · 极光银行网上银行沙盒 (Windows 一键启动)
echo   模拟环境 · 无真实资金效力
echo ===============================================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] 首次启动：创建 Python 虚拟环境...
    python -m venv .venv
    if errorlevel 1 (
        echo [错误] 未检测到 Python 3.11+，请先安装 Python。
        pause
        exit /b 1
    )
    echo [2/4] 安装项目依赖...
    .venv\Scripts\pip.exe install -r requirements.txt
)

if not exist "data" mkdir data

echo [3/4] 执行数据库迁移与确定性种子初始化（已有数据自动保留）...
.venv\Scripts\alembic.exe upgrade head
.venv\Scripts\python.exe -m backend.seed

echo [4/4] 启动极光银行服务：http://127.0.0.1:8000  (OpenAPI: http://127.0.0.1:8000/docs)
.venv\Scripts\uvicorn.exe backend.main:app --host 127.0.0.1 --port 8000
endlocal
