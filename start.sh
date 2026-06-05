#!/bin/bash
set -e

echo "========================================"
echo "  法院案件智能调度系统 - 一键启动脚本"
echo "========================================"
echo ""

BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$BASE_DIR"

export PYTHONPATH="$BASE_DIR:$PYTHONPATH"

if [ ! -f .env ]; then
    echo "⚠️  未找到 .env 文件，复制 .env.example..."
    cp .env.example .env
fi

mkdir -p uploads logs exports

echo "1️⃣  检查 PostgreSQL..."
if ! pgrep -x "postgres" > /dev/null 2>&1; then
    PG_DATA=$(brew --prefix postgresql@18 2>/dev/null)/var/postgresql@18
    if [ ! -d "$PG_DATA" ]; then
        PG_DATA=$(brew --prefix postgresql@16 2>/dev/null)/var/postgresql@16
    fi
    if [ ! -d "$PG_DATA" ]; then
        PG_DATA=$(brew --prefix postgresql@15 2>/dev/null)/var/postgresql@15
    fi
    if [ ! -d "$PG_DATA" ]; then
        PG_DATA=$(brew --prefix postgresql@14 2>/dev/null)/var/postgresql@14
    fi
    if [ -d "$PG_DATA" ]; then
        pg_ctl -D "$PG_DATA" start -l "$BASE_DIR/logs/postgres.log" 2>/dev/null || true
        echo "   ✅ PostgreSQL 已启动"
    else
        echo "   ⚠️  未找到 PostgreSQL 数据目录，请手动启动"
    fi
else
    echo "   ℹ️  PostgreSQL 已在运行"
fi

DB_NAME="court_system"
DB_USER="postgres"
if ! psql -U "$DB_USER" -lqt 2>/dev/null | cut -d \| -f 1 | grep -qw "$DB_NAME"; then
    echo "   � 创建数据库 $DB_NAME ..."
    createdb -U "$DB_USER" "$DB_NAME" 2>/dev/null || true
fi

echo ""
echo "2️⃣  检查 Redis..."
if command -v redis-server &> /dev/null; then
    if ! redis-cli ping > /dev/null 2>&1; then
        redis-server --daemonize yes 2>/dev/null || true
        echo "   ✅ Redis 已启动"
    else
        echo "   ℹ️  Redis 已在运行"
    fi
else
    echo "   ⚠️  Redis 未安装，Celery 任务将不可用"
    echo "   安装: brew install redis"
fi

echo ""
echo "3️⃣  运行数据库迁移..."
alembic upgrade head
echo "   ✅ 数据库迁移完成"

echo ""
echo "4️⃣  初始化系统数据..."
python -m app.scripts.init_data 2>&1 | tail -20
echo "   ✅ 系统数据初始化完成"

echo ""
echo "5️⃣  启动 Celery Worker..."
pkill -f "celery.*worker" 2>/dev/null || true
sleep 1
if command -v redis-server &> /dev/null && redis-cli ping > /dev/null 2>&1; then
    nohup celery -A app.tasks.celery_app worker --loglevel=info --concurrency=2 -Q celery > logs/celery_worker.log 2>&1 &
    CELERY_WORKER_PID=$!
    echo "   ✅ Celery Worker 已启动 (PID: $CELERY_WORKER_PID)"
else
    echo "   ⚠️  跳过 Celery Worker (Redis 不可用)"
fi

echo ""
echo "6️⃣  启动 Celery Beat..."
pkill -f "celery.*beat" 2>/dev/null || true
sleep 1
if command -v redis-server &> /dev/null && redis-cli ping > /dev/null 2>&1; then
    nohup celery -A app.tasks.celery_app beat --loglevel=info > logs/celery_beat.log 2>&1 &
    CELERY_BEAT_PID=$!
    echo "   ✅ Celery Beat 已启动 (PID: $CELERY_BEAT_PID)"
else
    echo "   ⚠️  跳过 Celery Beat (Redis 不可用)"
fi

echo ""
echo "7️⃣  启动 FastAPI 服务..."
echo ""
echo "📋 服务列表:"
echo "   - API 文档:     http://localhost:8000/docs"
echo "   - API Redoc:    http://localhost:8000/redoc"
echo "   - 健康检查:     http://localhost:8000/health"
echo ""
echo "🔐 默认账号:"
echo "   - 系统管理员: admin / admin123"
echo "   - 院领导:     leader1 / leader123"
echo "   - 法官:       judge1 / judge123"
echo "   - 书记员:     clerk1 / clerk123"
echo "   - 律师:       lawyer1 / lawyer123"
echo ""
echo "⏹️  停止命令: ./stop.sh 或 Ctrl+C"
echo ""
echo "========================================"
echo ""

uvicorn main:app --host 0.0.0.0 --port 8000 --reload
