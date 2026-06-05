#!/bin/bash

echo "========================================"
echo "  停止服务"
echo "========================================"
echo ""

echo "1️⃣  停止 API 服务..."
pkill -f "uvicorn.*main:app"
echo "   ✅ API 服务已停止"

echo ""
echo "2️⃣  停止 Celery Worker..."
pkill -f "celery.*worker"
echo "   ✅ Celery Worker 已停止"

echo ""
echo "3️⃣  停止 Celery Beat..."
pkill -f "celery.*beat"
echo "   ✅ Celery Beat 已停止"

echo ""
echo "4️⃣  停止 Flower..."
pkill -f "celery.*flower"
echo "   ✅ Flower 已停止"

echo ""
echo "⚠️  PostgreSQL 和 Redis 保持运行"
echo ""
echo "✅ 所有应用服务已停止"
echo ""
