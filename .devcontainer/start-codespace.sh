#!/usr/bin/env bash
set -euo pipefail

# Idempotently start AURORA BANK server on port 8000 inside GitHub Codespaces
if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
  echo "AURORA BANK is already running on port 8000."
  exit 0
fi

mkdir -p data
alembic upgrade head >/dev/null 2>&1 || true
python -m backend.seed >/dev/null 2>&1 || true

nohup uvicorn backend.main:app --host 0.0.0.0 --port 8000 > /tmp/aurora-bank.log 2>&1 &

for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    echo "============================================================="
    echo " AURORA BANK · 极光银行已在 GitHub Codespaces 8000 端口启动!"
    echo " 请在 Codespaces Ports 面板点击 8000 端口对应的预览链接打开。"
    echo " 演示账号：alice / bob / corp_maker / corp_l1 / admin (Aurora@2026)"
    echo "============================================================="
    exit 0
  fi
  sleep 0.5
done

echo "AURORA BANK failed to become healthy; check /tmp/aurora-bank.log"
cat /tmp/aurora-bank.log || true
exit 1
