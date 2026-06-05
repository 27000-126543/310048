from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import api_router
from app.core.config import settings
from app.core.database import Base, engine
from app.core.logging_config import setup_logging
from app.middleware.request_id import RequestIDMiddleware
from app.middleware.logging import LoggingMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.tasks.celery_app import celery_app
from app.websocket.manager import ws_manager

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    await ws_manager.startup()
    
    yield
    
    await ws_manager.shutdown()
    await engine.dispose()


app = FastAPI(
    title="审判机关案件全流程智能调度与质控系统",
    description="大型审判机关案件全流程智能调度与质控系统API接口文档",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(RequestIDMiddleware)
app.add_middleware(LoggingMiddleware)
app.add_middleware(RateLimitMiddleware)

app.include_router(api_router, prefix=settings.API_V1_PREFIX)


@app.get("/health")
async def health_check():
    celery_workers = 0
    try:
        result = celery_app.control.inspect().ping()
        celery_workers = len(result or {})
    except Exception:
        pass
    return {
        "status": "healthy",
        "celery_worker_count": celery_workers,
        "websocket_connections": ws_manager.connection_count
    }


@app.get("/")
async def root():
    return JSONResponse(
        status_code=200,
        content={
            "message": "审判机关案件全流程智能调度与质控系统API",
            "version": "1.0.0",
            "docs_url": "/docs",
            "redoc_url": "/redoc"
        }
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=settings.API_PORT,
        reload=True,
        workers=4
    )
