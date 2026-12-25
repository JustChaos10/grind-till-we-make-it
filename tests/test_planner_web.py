"""Boundary checks use fake identities and never touch plant data."""
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from managed_identity import IAP_HEADER, IAP_ISSUER, IAP_JWKS, IAPKeys
from planner_web import PlannerWeb, TenantPlannerWeb, password_hash


def test_managed_sign_in_requires_a_valid_workspace_assertion_and_enforces_local_roles(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = jwt.algorithms.ECAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    key_reads = []

    def key_endpoint(request):
        assert str(request.url) == IAP_JWKS
        key_reads.append(request.url)
        return httpx.Response(200, json={"keys": [{**jwk, "kid": "provider-key", "alg": "ES256"}]})

    async def backend(scope, receive, send):
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        headers = dict(scope["headers"])
        assert IAP_HEADER.encode() not in headers
        assert b"x-goog-authenticated-user-email" not in headers
        await JSONResponse({"authorization": headers[b"authorization"].decode()})(scope, receive, send)

    audience = "/projects/123/global/backendServices/456"
    origin = "https://managed.test"
    admin_token = "a" * 64
    app = PlannerWeb(
        origin=origin, iap_audience=audience, iap_keys=IAPKeys(httpx.MockTransport(key_endpoint)),
        users={"lee": {"subject": "accounts.google.com:123", "role": "reviewer"},
               "operator": {"subject": "accounts.google.com:456", "role": "admin"}},
        token="planner-token", admin_tokens={"operator": admin_token}, static_dir=tmp_path, backend=backend,
    )
    app.workspace_links["lee"] = ("https://second.test",)
    now = int(time.time())

    def assertion(claims=None, key=private_key, kid="provider-key"):
        return jwt.encode(
            {"iss": IAP_ISSUER, "aud": audience, "sub": "accounts.google.com:123",
             "iat": now, "exp": now + 300, "email": "local-admin@example.invalid", **(claims or {})},
            key, algorithm="ES256", headers={"kid": kid},
        )

    with TestClient(app, base_url=origin) as web:
        assert web.get("/", auth=("lee", "password")).status_code == 401
        assert web.get("/", headers={"x-goog-authenticated-user-email": "local-admin@example.invalid"}).status_code == 401
        assert web.get("/", headers=[(IAP_HEADER, assertion()), (IAP_HEADER, assertion())]).status_code == 401
        for claims in (
            {"aud": "/other/workspace"}, {"aud": [audience]}, {"sub": "unknown"}, {"iss": "https://wrong.test"},
            {"iat": now - 600, "exp": now - 60}, {"iat": now + 90}, {"exp": now + 661},
        ):
            assert web.get("/", headers={IAP_HEADER: assertion(claims)}).status_code == 401
        forged = assertion(key=ec.generate_private_key(ec.SECP256R1()))
        assert web.get("/", headers={IAP_HEADER: forged}).status_code == 401
        assert web.get("/", headers={IAP_HEADER: assertion(kid="different-key")}).status_code == 401
        reviewer = {IAP_HEADER: assertion(), "x-goog-authenticated-user-email": "spoofed@example.invalid"}
        navigation = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"}
        assert web.get("/", headers={**reviewer, **navigation}).status_code == 200
        assert web.get("/api/catalog", headers={**reviewer, **navigation}).status_code == 403
        assert web.get("/api/workspaces", headers=reviewer).json() == {"destinations": ["https://second.test"]}
        catalog = web.get("/api/catalog", headers=reviewer)
        assert catalog.headers["x-indoflow-access"] == "reviewer"
        assert catalog.json() == {"authorization": "Bearer planner-token"}
        assert web.get("/admin", headers=reviewer).status_code == 404
        assert web.post("/api/schedule/optimize", headers={**reviewer, "Origin": origin}, json={}).status_code == 403
        administrator = {IAP_HEADER: assertion({"sub": "accounts.google.com:456"})}
        assert web.get("/admin", headers={**administrator, **navigation}).status_code == 200
        saved = web.post("/api/admin/schedule-expiration", headers={**administrator, "Origin": origin}, json={})
        assert saved.json() == {"authorization": f"Bearer {admin_token}"}
        assert len(key_reads) == 1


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


def test_factory_gateway_forwards_the_largest_production_event_batch():
    import asyncio

    from main import ProductionEventBatch
    from planner_web import TenantAPI

    reading = {"characteristic": "c" * 120, "measured_value": 10.123456789012345, "unit": "u" * 24,
               "nominal_value": 10.123456789012345, "lower_limit": 9.123456789012345, "upper_limit": 11.12345678901234}
    event = {"source": "s" * 80, "wo_number": "w" * 40, "stage": "Finishing", "event_type": "INSPECTION_RECORDED",
             "event_at": "2026-01-01T00:00:00.000000+00:00", "resource_id": "r" * 80, "lot_id": "l" * 100,
             "batch_id": "b" * 100, "quantity": 1_000_000, "readings": [reading] * 50}
    batch = json.dumps({"events": [{**event, "external_event_id": f"{index:0128}"} for index in range(200)]})
    ProductionEventBatch.model_validate_json(batch)
    forwarded = []

    def factory_api(request):
        forwarded.append((request.url.path, request.content.decode()))
        return httpx.Response(200, json={"accepted_count": 200})

    async def send(path):
        async with httpx.AsyncClient(transport=httpx.MockTransport(factory_api)) as api:
            gateway = httpx.ASGITransport(TenantAPI(api, 8101))
            async with httpx.AsyncClient(transport=gateway, base_url="https://north.test") as web:
                return await web.post(path, content=batch, headers={"Content-Type": "application/json"})

    accepted = asyncio.run(send("/api/import/production-events"))
    assert accepted.status_code == 200, accepted.text
    assert forwarded == [("/api/import/production-events", batch)]
    assert asyncio.run(send("/api/schedule/optimize")).status_code == 413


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
                 "/api/provenance/metrics", "/api/factory/metadata", "/api/import/freshness", "/api/exceptions",
                 "/api/factory/readiness",
                 "/api/work-orders/WO-1~a-001/traceability",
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
    assert web.get("/api/exceptions", auth=reviewer).status_code == 200
    assert web.post("/api/exceptions", auth=reviewer, json={}, headers={"Origin": "https://planner.test"}).status_code in {403, 404}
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


# Backend routes deliberately unreachable from the browser gateway, with the reason.
NOT_BROWSER_EXPOSED = {
    ("GET", "/api/admin/schedule-lifecycle"): "audit history is read with administrator API credentials",
    ("POST", "/api/import/published-schedules"): "factory-published plans arrive from integration jobs",
    ("POST", "/api/import/resource-utilization"): "machine-activity collectors post with source-bound credentials",
    ("POST", "/api/import/stage-queue-visits"): "queue collectors post with source-bound credentials",
}


def test_every_admin_and_import_route_is_allowlisted_or_explicitly_excluded():
    from fastapi.routing import APIRoute

    import main
    import planner_web

    routes = {
        (method, route.path)
        for route in main.app.routes if isinstance(route, APIRoute)
        for method in route.methods
        if route.path.startswith(("/api/admin/", "/api/import/"))
    }

    def reachable(method, path):
        if (method, path) in planner_web.ADMIN_ROUTES | planner_web.PLANNER_ROUTES:
            return True
        pattern = planner_web.ADMIN_DETAIL_ROUTES.get(method)
        concrete = path.replace("{batch_id}", "batch-1").replace("{schedule_id}", "schedule-1")
        return bool(pattern and pattern.fullmatch(concrete))

    missing = sorted(route for route in routes if not reachable(*route) and route not in NOT_BROWSER_EXPOSED)
    assert missing == [], "Add these routes to the planner gateway or to NOT_BROWSER_EXPOSED with a reason"
    stale = sorted(route for route in NOT_BROWSER_EXPOSED if route not in routes or reachable(*route))
    assert stale == []


def test_admin_gateway_forwards_quality_transfer_receipts_and_master_data_changes(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    planner_auth = ("planner", "plan-secret")
    admin_auth = ("admin", "admin-secret")
    users = {name: {"role": name, "password_hash": password_hash(secret)} for name, secret in (planner_auth, admin_auth)}
    admin_token = "b" * 64
    calls = []

    async def backend(scope, receive, send):
        await receive()
        calls.append((scope["method"], scope["path"], httpx.Headers(scope["headers"])["authorization"]))
        await JSONResponse({"ok": True})(scope, receive, send)

    origin = "https://planner.test"
    app = PlannerWeb(origin=origin, users=users, token="planner-token",
                     admin_tokens={"admin": admin_token}, static_dir=tmp_path, backend=backend)
    web = TestClient(app, base_url=origin)
    for path in ("/api/admin/quality/transfer-receipts", "/api/admin/master-data-change"):
        assert web.post(path, auth=planner_auth, json={}, headers={"Origin": origin}).status_code == 404
        assert web.post(path, auth=admin_auth, json={}, headers={"Origin": origin}).status_code == 200
    assert calls == [
        ("POST", "/api/admin/quality/transfer-receipts", f"Bearer {admin_token}"),
        ("POST", "/api/admin/master-data-change", f"Bearer {admin_token}"),
    ]


def test_reviewer_sessions_forward_the_read_only_reviewer_token(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    planner_auth = ("planner", "plan-secret")
    reviewer_auth = ("reviewer", "review-secret")
    users = {name: {"role": name, "password_hash": password_hash(secret)}
             for name, secret in (planner_auth, reviewer_auth)}
    seen = []

    async def backend(scope, receive, send):
        await receive()
        seen.append(httpx.Headers(scope["headers"])["authorization"])
        await JSONResponse({"ok": True})(scope, receive, send)

    origin = "https://planner.test"
    reviewer_token = "r" * 40
    app = PlannerWeb(origin=origin, users=users, token="planner-token-" + "p" * 30, admin_tokens={},
                     static_dir=tmp_path, backend=backend, reviewer_token=reviewer_token)
    web = TestClient(app, base_url=origin)
    assert web.get("/api/catalog", auth=planner_auth).status_code == 200
    assert web.get("/api/catalog", auth=reviewer_auth).status_code == 200
    assert seen == ["Bearer planner-token-" + "p" * 30, f"Bearer {reviewer_token}"]
    with pytest.raises(RuntimeError, match="reviewer API token"):
        PlannerWeb(origin=origin, users=users, token="planner-token-" + "p" * 30, admin_tokens={},
                   static_dir=tmp_path, backend=backend, reviewer_token="short").configure()


def test_reviewers_without_a_reviewer_token_log_a_warning(tmp_path, caplog):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    users = {"reviewer": {"role": "reviewer", "password_hash": password_hash("review-secret")}}

    async def backend(scope, receive, send):
        await JSONResponse({"ok": True})(scope, receive, send)

    with caplog.at_level("WARNING", logger="indoflow.planner_web"):
        PlannerWeb(origin="https://planner.test", users=users, token="planner-token-" + "p" * 30,
                   admin_tokens={}, static_dir=tmp_path, backend=backend).configure()
    assert "set a reviewer token" in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING", logger="indoflow.planner_web"):
        PlannerWeb(origin="https://planner.test", users=users, token="planner-token-" + "p" * 30,
                   admin_tokens={}, static_dir=tmp_path, backend=backend, reviewer_token="r" * 40).configure()
    assert "set a reviewer token" not in caplog.text



def one_workspace(tmp_path, backend, name="sam"):
    (tmp_path / "index.html").write_text("<html></html>")
    config = tmp_path / "tenants.json"
    config.write_text(json.dumps([{
        "origin": "https://north.test", "api_port": 8101, "api_token": "n" * 32,
        "users": {name: password_hash("north-secret")},
    }]))
    return TenantPlannerWeb(config_path=config, static_dir=tmp_path, transport=httpx.MockTransport(backend))


def test_workspace_gateway_forwards_the_signed_in_name_and_no_other(tmp_path):
    names = []

    def backend(request):
        names.append(request.headers.get_list("x-indoflow-user"))
        return httpx.Response(201, json={})

    app = one_workspace(tmp_path, backend, name="sam.lee@north")
    with TestClient(app, base_url="https://north.test") as web:
        response = web.post(
            "/api/schedules/plan-1/decisions", auth=("sam.lee@north", "north-secret"),
            json={"decision": "accepted", "reason": "fine"},
            headers={"Origin": "https://north.test", "X-IndoFlow-User": "mallory"},
        )
        assert response.status_code == 201, response.text
    assert names == [["sam.lee@north"]]


@pytest.mark.parametrize("name", ["Priya Nair", "-sam", "a" * 65, "zo\u00eb"])
def test_gateway_warns_about_account_names_the_api_would_not_record(tmp_path, caplog, name):
    (tmp_path / "index.html").write_text("<html></html>")
    web = PlannerWeb(origin="https://planner.test", users={name: password_hash("secret")}, token="t" * 40,
                     static_dir=tmp_path, backend=object())
    web.configure()
    assert "decisions will be recorded without this name" in caplog.text


@pytest.mark.parametrize("name", ["", "sam\n"])
def test_gateway_refuses_unusable_account_names(tmp_path, name):
    (tmp_path / "index.html").write_text("<html></html>")
    web = PlannerWeb(origin="https://planner.test", users={name: password_hash("secret")}, token="t" * 40,
                     static_dir=tmp_path, backend=object())
    with pytest.raises(RuntimeError, match="account name"):
        web.configure()


@pytest.mark.parametrize("deadline", [None, "5", "90"])
def test_workspace_gateway_never_gives_up_before_the_solve_deadline(tmp_path, monkeypatch, deadline):
    if deadline is None:
        monkeypatch.delenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", raising=False)
    else:
        monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", deadline)
    waits = []

    def backend(request):
        waits.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={})

    with TestClient(one_workspace(tmp_path, backend), base_url="https://north.test") as web:
        assert web.get("/api/catalog", auth=("sam", "north-secret")).status_code == 200
    # Other requests, such as large imports, keep at least the previous 30 seconds.
    assert waits[0] > float(deadline or 30) and waits[0] >= 30
