"""Boundary checks use fake identities and never touch plant data."""
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from planner_web import PlannerWeb, password_hash


@pytest.fixture
def web(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")

    async def backend(scope, receive, send):
        assert (b"authorization", b"Bearer server-only-test-token") in scope["headers"]
        assert not any(key == b"cookie" for key, _ in scope["headers"])
        if scope["path"] == "/api/schedule/optimize":
            assert (b"idempotency-key", b"test-request-1") in scope["headers"]
        await JSONResponse({"ok": True}, headers={"X-Request-ID": "backend-request-1"})(scope, receive, send)

    users = {
        "test-planner": password_hash("test-secret"),
        "test-reviewer": {"role": "reviewer", "password_hash": password_hash("review-secret")},
    }
    app = PlannerWeb(origin="https://planner.test", users=users,
                     token="server-only-test-token", static_dir=tmp_path, backend=backend)
    return TestClient(app, base_url="https://planner.test")


def test_signin_and_static(web):
    assert web.get("/").status_code == 401
    assert web.get("/", auth=("unknown", "test-secret")).status_code == 401
    assert web.get("/", auth=("test-planner", "wrong")).status_code == 401
    result = web.get("/", auth=("test-planner", "test-secret"))
    assert result.status_code == 200
    assert "Planner build" in result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert result.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in result.headers["content-security-policy"]
    assert result.headers["strict-transport-security"] == "max-age=31536000"
    assert "set-cookie" not in result.headers
    assert "server-only" not in result.text


def test_route_allowlist_and_csrf(web):
    web.auth = ("test-planner", "test-secret")
    assert web.get("/docs").status_code == 404
    assert web.get("/openapi.json").status_code == 404
    assert web.get("http://planner.test/").status_code == 400
    assert web.get("/api/catalog").json() == {"ok": True}
    assert web.get("/api/catalog").headers["x-request-id"] == "backend-request-1"
    for path in ["/api/work-orders?offset=0&limit=50", "/api/schedules", "/api/schedules/test-id",
                 "/api/provenance/metrics", "/api/factory/metadata", "/api/import/freshness",
                 "/api/stage-queue-history?work_order_id=test-id", "/api/resource-utilization?resource_id=test-id"]:
        assert web.get(path).status_code == 200
        assert web.post(path, json={}).status_code == 404
    assert web.get("/api/schedules/test-id/extra").status_code == 404
    assert web.get("/api/import/batches/test-id/rejections").status_code == 404
    assert web.get("/api/admin/schedule-retention").status_code == 404
    for path in ["/api/seed", "/api/admin/schedule-retention", "/api/import/erp-csv", "/api/import/calendar", "/api/import/resources",
                 "/api/import/stage-queue-visits", "/api/import/resource-utilization", "/api/unknown"]:
        assert web.post(path, json={}).status_code == 404
    for origin in [None, "https://attacker.test", "null"]:
        headers = {"origin": origin} if origin else {}
        assert web.post("/api/schedule/optimize", json={}, headers=headers).status_code == 403
    assert web.post("/api/schedule/optimize", content="{}", headers={"origin": "https://planner.test"}).status_code == 403
    assert web.post("/api/schedule/optimize", json={}, headers={"origin": "https://planner.test", "Idempotency-Key": "test-request-1", "Cookie": "session=private"}).status_code == 200
    assert web.get("/api/catalog", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert web.get("/", headers={"host": "attacker.test"}).status_code == 400
    assert web.get("/", auth=None, headers={"authorization": "Basic %bad"}).status_code == 401


def test_configuration_fails_closed(tmp_path):
    app = PlannerWeb(origin="http://planner.test", users={}, token="test", static_dir=tmp_path)
    with pytest.raises(RuntimeError, match="HTTPS"):
        app.configure()


def test_reviewer_scope_and_role_header(web):
    reviewer = ("test-reviewer", "review-secret")
    assert web.get("/", auth=reviewer).status_code == 200
    catalog = web.get("/api/catalog", auth=reviewer, headers={"X-IndoFlow-Access": "planner"})
    assert catalog.status_code == 200
    assert catalog.headers["X-IndoFlow-Access"] == "reviewer"
    assert web.get("/api/schedules/test-id/operations.csv", auth=reviewer).status_code == 200
    assert web.get("/api/catalog", auth=("test-planner", "test-secret")).headers["X-IndoFlow-Access"] == "planner"
    for endpoint in ("optimize", "simulate", "replay"):
        response = web.post(f"/api/schedule/{endpoint}", auth=reviewer, json={},
                            headers={"Origin": "https://planner.test", "X-IndoFlow-Access": "planner"})
        assert response.status_code == 403
        assert response.json()["detail"] == "Reviewer accounts have read-only access"
    assert web.post("/api/admin/schedule-retention", auth=reviewer, json={}).status_code == 404


def test_unknown_access_role_fails_closed(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    users = {"test-user": {"role": "admin", "password_hash": password_hash("test-secret")}}
    app = PlannerWeb(origin="https://planner.test", users=users, token="test", static_dir=tmp_path)
    with pytest.raises(RuntimeError, match="Invalid planner credential record"):
        app.configure()


def test_real_built_ui_and_api(client, monkeypatch):
    from pathlib import Path
    import re

    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        pytest.skip("Run npm run build in frontend to check the production UI")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "integration-test-token")
    app = PlannerWeb(origin="https://planner.test", users={"test-planner": password_hash("test-secret")},
                     token="integration-test-token", static_dir=dist)
    web = TestClient(app, base_url="https://planner.test")
    assert web.get("/").status_code == 401
    web.auth = ("test-planner", "test-secret")
    page = web.get("/")
    assert page.status_code == 200
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
    assert assets
    for asset in assets:
        assert web.get(asset).status_code == 200
    assert web.get("/api/catalog").status_code == 200
    assert web.get("/api/flow-board").status_code == 200
    for path in ["/api/work-orders?offset=0&limit=50", "/api/schedules", "/api/provenance/metrics"]:
        response = web.get(path)
        assert response.status_code == 200
        assert response.headers["x-request-id"]
    response = web.get("/api/schedules/nonexistent-version")
    assert response.status_code == 404
    assert response.json()["detail"] == "Schedule not found"
    assert web.post("/api/seed", json={}, headers={"origin": "https://planner.test"}).status_code == 404
    assert web.post("/api/schedule/optimize", json={}).status_code == 403


def test_invalid_login_throttle_is_bounded(web, monkeypatch):
    import planner_web

    calls = []
    real_verify = planner_web.verify_password

    def counted_verify(password, encoded):
        calls.append(1)
        return real_verify(password, encoded)

    monkeypatch.setattr(planner_web, "verify_password", counted_verify)
    for _ in range(5):
        assert web.get("/", auth=("test-planner", "wrong")).status_code == 401
    for _ in range(3):
        result = web.get("/", auth=("test-planner", "wrong"))
        assert result.status_code == 429
        assert result.headers["retry-after"] == "60"
        assert result.headers["x-request-id"]
    assert len(calls) == 5
    for index in range(100):
        result = web.get("/", auth=(f"unknown-{index}", "wrong"))
        assert result.status_code == (401 if index < 5 else 429)
    assert len(calls) == 10
    assert len(web.app.login_attempts) == 2
    attempt = web.app.login_attempts["test-planner"]
    attempt[0] -= 61
    assert web.get("/", auth=("test-planner", "test-secret")).status_code == 200


def test_authenticated_browser_fanout_and_cache_expiry(web, monkeypatch):
    import asyncio
    import httpx
    import planner_web

    calls = []
    real_verify = planner_web.verify_password

    def counted_verify(password, encoded):
        calls.append(1)
        return real_verify(password, encoded)

    monkeypatch.setattr(planner_web, "verify_password", counted_verify)
    assert web.get("/", auth=("test-planner", "test-secret")).status_code == 200

    async def fanout():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app),
                                    base_url="https://planner.test",
                                    auth=("test-planner", "test-secret")) as browser:
            responses = await asyncio.gather(*(browser.get(path) for path in
                ["/", "/api/catalog", "/api/work-orders", "/api/schedules"] * 4))
            assert all(response.status_code == 200 for response in responses)

    asyncio.run(fanout())
    assert len(calls) == 1
    assert web.get("/", auth=("test-planner", "wrong")).status_code == 401
    assert len(calls) == 2
    expires, fingerprint, encoded = web.app.verified_credentials["test-planner"]
    web.app.verified_credentials["test-planner"] = (expires - 61, fingerprint, encoded)
    assert web.get("/", auth=("test-planner", "test-secret")).status_code == 200
    assert len(calls) == 3
    assert len(web.app.verified_credentials) == 1
    web.app.users["test-planner"] = password_hash("replacement-secret")
    assert web.get("/", auth=("test-planner", "test-secret")).status_code == 401
    assert web.get("/", auth=("test-planner", "replacement-secret")).status_code == 200
