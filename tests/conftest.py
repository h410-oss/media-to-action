import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("CELERY_BROKER_URL", "redis://localhost:6379/0")
os.environ.setdefault("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")

from backend.app.core import database  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models.base import Base  # noqa: E402
from backend.app.models import job as _job_models  # noqa: E402,F401


test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSession = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
database.engine = test_engine
database.SessionLocal.configure(bind=test_engine)


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    yield
    Base.metadata.drop_all(bind=test_engine)


@pytest.fixture
def db_session():
    session = TestSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(monkeypatch):
    from backend.app.api import routes

    monkeypatch.setattr(routes, "enqueue_process_job", lambda _job_id: None)
    monkeypatch.setattr(routes, "enqueue_dispatch_job", lambda _job_id: None)
    with TestClient(app) as test_client:
        yield test_client
