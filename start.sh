#!/usr/bin/env bash
set -euo pipefail

echo "==============================================================="
echo "  AURORA BANK · 极光银行网上银行沙盒 (macOS / Linux 启动脚本)"
echo "  模拟环境 · 无真实资金效力"
echo "==============================================================="

PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/4] 首次启动：创建 Python 虚拟环境..."
  "$PYTHON_BIN" -m venv .venv
  echo "[2/4] 安装项目依赖..."
  .venv/bin/pip install -r requirements.txt
fi

mkdir -p data

echo "[3/4] 执行数据库迁移与确定性种子初始化（再次启动保留已有数据）..."
.venv/bin/alembic upgrade head
.venv/bin/python -m backend.seed

echo "[4/4] 启动服务：http://127.0.0.1:8000 (OpenAPI: http://127.0.0.1:8000/docs)"
exec .venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
