import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from main import lifespan
from request_telemetry import RequestTelemetry


def test_logs_request_id_route_template_and_status(caplog):
    api = FastAPI()
    api.add_middleware(RequestTelemetry)

    @api.get("/jobs/{job_id}")
    def get_job(job_id: str):
        return {"ok": True}

    @api.get("/failure")
    def fail():
        raise RuntimeError("test")

    with caplog.at_level(logging.INFO, logger="uvicorn.error.indoflow.requests"):
        with TestClient(api, raise_server_exceptions=False) as client:
            ok = client.get("/jobs/private-123?query=private-value", headers={"Authorization": "Bearer private-token"})
            missing = client.get("/private-404")
            error = client.get("/failure")
    assert (ok.status_code, missing.status_code, error.status_code) == (200, 404, 500)
    events = [r.message for r in caplog.records if r.name == "uvicorn.error.indoflow.requests"]
    assert len(events) == 3
    assert ok.headers["x-request-id"] in events[0] and "route=/jobs/{job_id} status=200" in events[0]
    assert missing.headers["x-request-id"] in events[1] and "route=unmatched status=404" in events[1]
    assert "route=/failure status=500" in events[2]
    assert all("private" not in event for event in events)


@pytest.mark.asyncio
async def test_production_rejects_shared_privileged_credential(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "same")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "same")
    with pytest.raises(RuntimeError, match="separate"):
        async with lifespan(FastAPI()):
            pass


@pytest.mark.asyncio
@pytest.mark.parametrize("weak", ["INDOFLOW_API_TOKEN", "INDOFLOW_ADMIN_TOKEN"])
async def test_production_rejects_short_bearer_tokens(monkeypatch, weak):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@db.invalid/indoflow")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "a" * 40)
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "b" * 40)
    monkeypatch.setenv(weak, "short-token")
    with pytest.raises(RuntimeError, match=f"{weak} to be at least 32 characters"):
        async with lifespan(FastAPI()):
            pass


@pytest.mark.asyncio
async def test_production_rejects_a_reviewer_token_that_repeats_another_credential(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@db.invalid/indoflow")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "a" * 40)
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "b" * 40)
    monkeypatch.setenv("INDOFLOW_REVIEWER_TOKEN", "a" * 40)
    with pytest.raises(RuntimeError, match="reviewer token different"):
        async with lifespan(FastAPI()):
            pass
