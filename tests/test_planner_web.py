"""Boundary checks use fake identities and never touch plant data."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from planner_web import PlannerWeb, TenantPlannerWeb, password_hash


def test_factory_hosts_isolate_records_permissions_and_upstream_credentials(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    config = tmp_path / "tenants.json"
    config.write_text(json.dumps([
        {
            "origin": "https://north.test", "api_port": 8101, "api_token": "n" * 32,
            "users": {"sam": password_hash("north-secret")},
            "workspace_links": {"sam": ["https://south.test"]},
        },
        {
            "origin": "https://south.test", "api_port": 8102, "api_token": "s" * 32,
            "users": {"sam": {"role": "reviewer", "password_hash": password_hash("south-secret")}},
        },
    ]))
    calls = []

    def backend(request):
        port = request.url.port
        calls.append(port)
        assert request.url.host == "127.0.0.1"
        assert request.headers["authorization"] == "Bearer " + ("n" if port == 8101 else "s") * 32
        assert request.headers["host"] == f"127.0.0.1:{port}"
        assert "cookie" not in request.headers
        assert "x-forwarded-host" not in request.headers
        if request.method == "POST":
            assert port == 8101
            assert json.loads(request.content) == {"time_limit_seconds": 1}
            assert request.headers["idempotency-key"] == "north-solve-1"
        if request.url.path.endswith(".csv"):
            assert request.url.params["tz"] == "UTC"
            return httpx.Response(200, text="work_order\nN-1", headers={
                "Content-Disposition": "attachment; filename=schedule.csv",
            })
        return httpx.Response(200, json={"factory_port": port}, headers={"Set-Cookie": "api-cookie=private"})

    app = TenantPlannerWeb(config_path=config, static_dir=tmp_path, transport=httpx.MockTransport(backend))
    with TestClient(app, base_url="https://north.test") as web:
        north = ("sam", "north-secret")
        south = ("sam", "south-secret")
        assert web.get("/", auth=north).status_code == 200
        links = web.get("/api/workspaces", auth=north)
        assert links.json() == {"destinations": ["https://south.test"]}
        assert links.headers["cache-control"] == "no-store"
        assert web.get("/api/workspaces").status_code == 401
        nav = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
               "Sec-Fetch-Dest": "document", "Sec-Fetch-User": "?1"}
        assert web.get("https://south.test/", headers=nav, auth=north).status_code == 401
        assert web.get("https://south.test/", headers=nav, auth=south).status_code == 200
        assert web.get("https://south.test/", headers={**nav, "Sec-Fetch-User": "?0"}, auth=south).status_code == 403
        assert web.get("https://south.test/api/workspaces", headers=nav, auth=south).status_code == 403
        assert web.get("https://south.test/api/workspaces", auth=south).json() == {"destinations": []}
        assert not calls
        first = web.get("/api/catalog", auth=north, headers={"X-Forwarded-Host": "south.test", "Cookie": "x=1"})
        assert first.json() == {"factory_port": 8101}
        assert first.headers["x-indoflow-access"] == "planner"
        assert first.headers["x-indoflow-workspace-links"] == "yes"
        assert "set-cookie" not in first.headers
        assert web.get("https://south.test/api/catalog", auth=north).status_code == 401
        second = web.get("https://south.test/api/catalog", auth=south)
        assert second.json() == {"factory_port": 8102}
        assert second.headers["x-indoflow-access"] == "reviewer"
        assert second.headers["x-indoflow-workspace-links"] == "no"
        assert web.get("/api/catalog", auth=south).status_code == 401
        assert web.get("https://unknown.test/api/catalog", auth=north).status_code == 400
        assert web.get("/api/catalog", auth=north, headers=[("host", "north.test"), ("host", "south.test")]).status_code == 400
        assert web.post("https://south.test/api/schedule/optimize", auth=south, json={}).status_code == 403
        assert web.post("/api/schedule/optimize", auth=north, json={},
                        headers={"Origin": "https://south.test"}).status_code == 403
        assert web.post("/api/import/erp-feed", auth=north, json={}).status_code == 404
        assert web.post("/api/schedule/optimize", auth=north, json={"x": "a" * 66000},
                        headers={"Origin": "https://north.test"}).status_code == 413
        solved = web.post("/api/schedule/optimize", auth=north, json={"time_limit_seconds": 1}, headers={
            "Origin": "https://north.test", "Idempotency-Key": "north-solve-1",
        })
        assert solved.json() == {"factory_port": 8101}
        csv = web.get("/api/schedules/example/operations.csv?tz=UTC", auth=north)
        assert csv.text == "work_order\nN-1"
        assert csv.headers["content-disposition"] == "attachment; filename=schedule.csv"
        assert calls == [8101, 8102, 8101, 8101]


@pytest.mark.parametrize("links", [
    [], {"unknown": ["https://south.test"]}, {"sam": ["https://unknown.test"]},
    {"sam": ["https://north.test"]}, {"sam": ["https://south.test", "https://south.test"]},
    {"sam": "https://south.test"},
])
def test_factory_hosts_reject_invalid_workspace_links(tmp_path, links):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    config = tmp_path / "tenants.json"
    north = {"origin": "https://north.test", "api_port": 8101, "api_token": "n" * 32,
             "users": {"sam": password_hash("north-secret")}}
    south = {**north, "origin": "https://south.test", "api_port": 8102, "api_token": "s" * 32}
    east = {**north, "origin": "https://east.test", "api_port": 8103, "api_token": "e" * 32}
    config.write_text(json.dumps([{**north, "workspace_links": links}, south, east]))
    app = TenantPlannerWeb(config_path=config, static_dir=tmp_path)
    with pytest.raises(RuntimeError, match="Workspace links"), TestClient(app):
        pass


@pytest.mark.parametrize("repeated", ["origin", "api_port", "api_token"])
def test_factory_hosts_reject_shared_routing_configuration(tmp_path, repeated):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    config = tmp_path / "tenants.json"
    north = {"origin": "https://north.test", "api_port": 8101, "api_token": "n" * 32,
             "users": {"sam": password_hash("north-secret")}}
    south = {**north, "origin": "https://south.test", "api_port": 8102, "api_token": "s" * 32}
    south[repeated] = north[repeated]
    config.write_text(json.dumps([north, south]))
    app = TenantPlannerWeb(config_path=config, static_dir=tmp_path)
    with pytest.raises(RuntimeError, match="must be distinct"), TestClient(app):
        pass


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
    users = {"test-user": {"role": "owner", "password_hash": password_hash("test-secret")}}
    app = PlannerWeb(origin="https://planner.test", users=users, token="test", static_dir=tmp_path)
    with pytest.raises(RuntimeError, match="Invalid planner credential record"):
        app.configure()


def test_browser_admin_routes_keep_named_api_credentials_server_side(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    planner_auth = ("planner", "plan-secret")
    reviewer_auth = ("reviewer", "review-secret")
    admin_auth = ("admin", "admin-secret")
    users = {}
    for role, password in (planner_auth, reviewer_auth, admin_auth):
        users[role] = {"role": role, "password_hash": password_hash(password)}
    admin_token = "a" * 64
    calls = []

    async def backend(scope, receive, send):
        request = httpx.Headers(scope["headers"])
        payload = b""
        more = True
        while more:
            result = await receive()
            payload += result.get("body", b"")
            more = result.get("more_body", False)
        calls.append((scope["path"], request["authorization"], payload, request.get("x-source-timestamp")))
        await JSONResponse({"ok": True})(scope, receive, send)

    origin = "https://planner.test"
    app = PlannerWeb(origin=origin, users=users, token="planner-token",
                     admin_tokens={"admin": admin_token}, static_dir=tmp_path, backend=backend)
    web = TestClient(app, base_url=origin)
    assert web.get("/admin").status_code == 401
    assert web.get("/admin", auth=planner_auth).status_code == 404
    assert web.get("/admin", auth=reviewer_auth).status_code == 404
    assert web.get("/admin", auth=admin_auth).text == "<html>Planner build</html>"
    preview = "/api/import/erp-csv/preview"
    timestamp = "2026-01-02T08:00:00Z"
    headers = {"Origin": origin, "Content-Type": "text/csv", "X-Source-Timestamp": timestamp}
    assert web.post(preview, auth=planner_auth, content=b"sku", headers=headers).status_code == 404
    assert web.post(preview, auth=admin_auth, content=b"sku", headers={
        **headers, "Origin": "https://other.test",
    }).status_code == 403
    assert web.post(preview, auth=admin_auth, json={}, headers={"Origin": origin}).status_code == 403
    assert web.post(preview, auth=admin_auth, content=b"sku", headers=headers).status_code == 200
    detail = "/api/schedules/saved-one/archive"
    assert web.put(detail, auth=planner_auth, json={"archived": False}, headers={"Origin": origin}).status_code == 404
    assert web.put(detail, auth=admin_auth, json={"archived": False}).status_code == 403
    assert web.put(detail, auth=admin_auth, json={"archived": False}, headers={"Origin": origin}).status_code == 200
    assert web.post("/api/schedule/optimize", auth=admin_auth, json={}, headers={"Origin": origin}).status_code == 403
    assert web.get("/api/catalog", auth=admin_auth).headers["X-IndoFlow-Access"] == "admin"
    assert calls == [
        (preview, f"Bearer {admin_token}", b"sku", timestamp),
        (detail, f"Bearer {admin_token}", b'{"archived":false}', None),
        ("/api/catalog", "Bearer planner-token", b"", None),
    ]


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
