$ErrorActionPreference = "Stop"
Write-Host "===============================================================" -ForegroundColor Cyan
Write-Host "  AURORA BANK · 极光银行网上银行沙盒 (PowerShell 启动脚本)" -ForegroundColor Cyan
Write-Host "  模拟环境 · 无真实资金效力" -ForegroundColor Yellow
Write-Host "===============================================================" -ForegroundColor Cyan

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "[1/4] 首次启动：创建 Python 虚拟环境..."
    python -m venv .venv
    Write-Host "[2/4] 安装锁定依赖..."
    & .venv\Scripts\pip.exe install -r requirements.txt
}

New-Item -ItemType Directory -Force -Path data | Out-Null

Write-Host "[3/4] 执行数据库迁移与确定性初始化（再次启动自动保留数据）..."
& .venv\Scripts\alembic.exe upgrade head
& .venv\Scripts\python.exe -m backend.seed

Write-Host "[4/4] 启动服务：http://127.0.0.1:8000 (API 文档: http://127.0.0.1:8000/docs)" -ForegroundColor Green
& .venv\Scripts\uvicorn.exe backend.main:app --host 127.0.0.1 --port 8000
