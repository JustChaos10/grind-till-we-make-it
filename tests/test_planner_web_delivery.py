"""What the planner gateway sends over the network: compressed text, and build files the browser may keep."""
import gzip
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse, Response, StreamingResponse

from planner_web import PlannerWeb, TenantPlannerWeb, password_hash

ORIGIN = "https://planner.test"
AUTH = ("test-planner", "test-secret")
KEPT = "private, max-age=31536000, immutable"
SCRIPT = "/assets/index-Ab3_x-9Q.js"
# Larger than one file chunk, so the gateway has to collect the whole file before compressing it.
SCRIPT_TEXT = "".join(f"export const value{number} = {number};\n" for number in range(6000))
ROWS = {"orders": [{"wo_number": f"WO-{number:05}", "status": "QUEUED"} for number in range(400)]}


@pytest.fixture
def web(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>Planner build</html>" + " " * 3000)
    (tmp_path / "assets" / "index-Ab3_x-9Q.js").write_bytes(SCRIPT_TEXT.encode())
    (tmp_path / "assets" / "font-Q1w2E3r4.woff2").write_bytes(b"\0" * 5000)
    (tmp_path / "assets" / "plain.js").write_bytes(SCRIPT_TEXT.encode())
    (tmp_path / "erp-import-template.csv").write_text("wo_number,sku_code\n" * 200)

    async def backend(scope, receive, send):
        path = scope["path"]
        if path == "/api/factory/metadata":
            response = JSONResponse({"small": True})
        elif path == "/api/factory/readiness":
            response = JSONResponse(ROWS, status_code=422)
        elif path == "/api/schedules/sv-1/operations.csv":
            response = StreamingResponse(iter(["wo_number,stage\n" * 100] * 3), media_type="text/csv")
        elif path == "/api/provenance/metrics":
            response = Response(gzip.compress(json.dumps(ROWS).encode()), media_type="application/json",
                                headers={"Content-Encoding": "gzip"})
        else:
            response = JSONResponse(ROWS)
        await response(scope, receive, send)

    app = PlannerWeb(origin=ORIGIN, users={"test-planner": password_hash("test-secret")},
                     token="server-only-test-token", static_dir=tmp_path, backend=backend)
    client = TestClient(app, base_url=ORIGIN)
    client.auth = AUTH
    return client


def wire(web, method, path, **kwargs):
    """The response and the bytes as sent, before the client undoes any compression."""
    with web.stream(method, path, **kwargs) as response:
        return response, b"".join(response.iter_raw())


@pytest.mark.parametrize("path, plain", [
    ("/api/catalog", None),
    (SCRIPT, SCRIPT_TEXT.encode()),
])
def test_a_large_answer_is_sent_compressed_and_unchanged(web, path, plain):
    identity, body = wire(web, "GET", path, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in identity.headers
    assert plain is None or body == plain
    response, sent = wire(web, "GET", path, headers={"Accept-Encoding": "br, gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["vary"] == "Accept-Encoding"
    assert int(response.headers["content-length"]) == len(sent) < len(body) / 3
    assert gzip.decompress(sent) == body


def test_the_page_and_a_planning_result_are_compressed(web):
    assert wire(web, "GET", "/")[0].headers["content-encoding"] == "gzip"
    solve, sent = wire(web, "POST", "/api/schedule/optimize", json={}, headers={"Origin": ORIGIN})
    assert solve.headers["content-encoding"] == "gzip"
    assert json.loads(gzip.decompress(sent)) == ROWS


@pytest.mark.parametrize("method, path, headers", [
    ("GET", "/api/catalog", {"Accept-Encoding": "gzip;q=0, br"}),
    # A link on another page chooses a query string (BREACH).
    ("GET", "/api/work-orders?query=WO-0", {}),
    ("GET", "/api/factory/metadata", {}),
    ("GET", "/api/factory/readiness", {}),
    ("GET", "/api/schedules/sv-1/operations.csv", {}),
    ("GET", "/assets/font-Q1w2E3r4.woff2", {}),
    ("HEAD", SCRIPT, {}),
], ids=["refused", "query", "small", "error", "streamed", "font", "head"])
def test_what_is_left_uncompressed(web, method, path, headers):
    response, sent = wire(web, method, path, headers=headers)
    assert "content-encoding" not in response.headers
    identity, plain = wire(web, method, path, headers={"Accept-Encoding": "identity"})
    assert (response.status_code, sent) == (identity.status_code, plain)


def test_an_answer_that_is_already_compressed_passes_through(web):
    response = web.get("/api/provenance/metrics")
    assert response.headers["content-encoding"] == "gzip"
    assert response.json() == ROWS


def test_only_hashed_build_files_may_be_kept_by_the_browser(web):
    first = web.get(SCRIPT)
    assert first.headers["cache-control"] == KEPT
    again = web.get(SCRIPT, headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cache-control"] == KEPT
    assert web.get("/assets/font-Q1w2E3r4.woff2").headers["cache-control"] == KEPT
    for path in ("/", "/index.html", "/assets/plain.js", "/assets/gone-Ab3_x-9Q.js", "/erp-import-template.csv",
                 "/api/catalog"):
        assert web.get(path).headers["cache-control"] == "no-store", path
    refused = web.get(SCRIPT, auth=("test-planner", "wrong"))
    assert refused.status_code == 401
    assert refused.headers["cache-control"] == "no-store"


def test_a_workspace_gateway_compresses_complete_answers_and_leaves_streamed_ones(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")
    config = tmp_path / "tenants.json"
    config.write_text(json.dumps([{
        "origin": "https://north.test", "api_port": 8101, "api_token": "n" * 32,
        "users": {"sam": password_hash("north-secret")},
    }]))

    async def rows():
        for _ in range(3):
            yield b"wo_number,stage\n" * 100

    def backend(request):
        if request.url.path.endswith(".csv"):
            return httpx.Response(200, content=rows(), headers={"Content-Type": "text/csv"})
        return httpx.Response(200, json=ROWS)

    app = TenantPlannerWeb(config_path=config, static_dir=tmp_path, transport=httpx.MockTransport(backend))
    with TestClient(app, base_url="https://north.test") as web:
        web.auth = ("sam", "north-secret")
        catalog, sent = wire(web, "GET", "/api/catalog")
        assert catalog.headers["content-encoding"] == "gzip"
        assert json.loads(gzip.decompress(sent)) == ROWS
        export, sent = wire(web, "GET", "/api/schedules/sv-1/operations.csv")
        assert "content-encoding" not in export.headers
        assert sent == b"wo_number,stage\n" * 300
