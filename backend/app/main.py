from contextlib import asynccontextmanager

import redis
from fastapi import FastAPI, HTTPException

from backend.app.api.routes import router
from backend.app.core.config import get_settings
from backend.app.core.database import check_database, create_db_and_tables
from backend.app.core.logging import configure_logging


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    settings = get_settings()
    settings.media_storage_dir.mkdir(parents=True, exist_ok=True)
    settings.media_temp_dir.mkdir(parents=True, exist_ok=True)
    create_db_and_tables()
    yield


app = FastAPI(
    title="media-to-action API",
    description="非構造データからアクション候補を抽出し、人の確認を経て出力する非同期APIです。",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(router)


@app.get("/health")
def health() -> dict[str, object]:
    checks: dict[str, str] = {}
    try:
        check_database()
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {exc.__class__.__name__}"
    try:
        client = redis.Redis.from_url(get_settings().celery_broker_url, socket_connect_timeout=2, socket_timeout=2)
        client.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {exc.__class__.__name__}"
    if any(value != "ok" for value in checks.values()):
        raise HTTPException(status_code=503, detail={"status": "degraded", "checks": checks})
    return {"status": "ok", "checks": checks}
