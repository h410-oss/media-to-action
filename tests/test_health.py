import pytest
from fastapi import HTTPException

from backend.app import main


def test_health_reports_database_and_redis(monkeypatch):
    class HealthyRedis:
        def ping(self):
            return True

    monkeypatch.setattr(main, "check_database", lambda: None)
    monkeypatch.setattr(main.redis.Redis, "from_url", lambda *args, **kwargs: HealthyRedis())
    assert main.health() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


def test_health_returns_503_when_redis_is_unavailable(monkeypatch):
    class BrokenRedis:
        def ping(self):
            raise ConnectionError("down")

    monkeypatch.setattr(main, "check_database", lambda: None)
    monkeypatch.setattr(main.redis.Redis, "from_url", lambda *args, **kwargs: BrokenRedis())
    with pytest.raises(HTTPException) as error:
        main.health()
    assert error.value.status_code == 503
    assert error.value.detail["checks"]["redis"].startswith("error")
