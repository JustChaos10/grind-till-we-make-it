"""Optional same-origin planner boundary. Run uvicorn planner_web:app behind TLS."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.middleware.exceptions import ExceptionMiddleware
from starlette.staticfiles import StaticFiles

from main import app as api_app

PLANNER_ROUTES = {
    ("GET", "/api/factory/metadata"),
    ("GET", "/api/catalog"),
    ("GET", "/api/work-orders"),
    ("GET", "/api/stage-queue-history"),
    ("GET", "/api/resource-utilization"),
    ("GET", "/api/schedules"),
    ("GET", "/api/published-schedules"),
    ("GET", "/api/provenance/metrics"),
    ("GET", "/api/flow-board"),
    ("GET", "/api/import/freshness"),
    ("POST", "/api/schedule/optimize"),
    ("POST", "/api/schedule/simulate"),
    ("POST", "/api/schedule/replay"),
}


def password_hash(password: str, salt: bytes | None = None) -> str:
    """Create a salted hash for a unique planner password; never store plaintext."""
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        kind, salt, digest = encoded.split("$")
        if kind != "scrypt" or len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(digest)) != 64:
            return False
        return hmac.compare_digest(password_hash(password, bytes.fromhex(salt)), encoded)
    except (ValueError, TypeError):
        return False


class PlannerWeb:
    def __init__(self, *, origin=None, users=None, token=None, static_dir=None, backend=api_app):
        self.origin = origin
        self.users = users
        self.token = token
        self.backend = backend
        self.static = StaticFiles(directory=static_dir or Path(__file__).parent / "frontend" / "dist",
                                  html=True, check_dir=False)
        self.static_app = ExceptionMiddleware(self.static)
        self.ready = False
        # At most one record per configured account plus one shared unknown-user bucket.
        self.login_attempts = {}
        self.verifications_inflight = 0
        # One short-lived credential fingerprint per approved account. The initial
        # HTML login warms this cache before browsers fan out asset/API requests.
        self.verified_credentials = {}
        self.credential_key = os.urandom(32)
        self.dummy_hash = password_hash("not-a-valid-planner-password")

    def configure(self):
        if self.ready:
            return
        self.origin = self.origin or os.environ["INDOFLOW_PLANNER_ORIGIN"]
        parsed = urlsplit(self.origin)
        if (parsed.scheme != "https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment
                or parsed.username or parsed.password):
            raise RuntimeError("INDOFLOW_PLANNER_ORIGIN must be an HTTPS origin without a trailing slash")
        if self.users is None:
            self.users = json.loads(Path(os.environ["INDOFLOW_PLANNER_USERS_FILE"]).read_text(encoding="utf-8"))
        if not isinstance(self.users, dict) or not self.users:
            raise RuntimeError("Configure an explicit nonempty planner username/hash map")
        password_hashes = {}
        roles = {}
        for name, account in self.users.items():
            role, encoded = "planner", account
            if isinstance(account, dict) and account.keys() == {"password_hash", "role"}:
                encoded, role = account["password_hash"], account["role"]
            if (not isinstance(name, str) or not name or ":" in name or not isinstance(encoded, str)
                    or role not in ("planner", "reviewer")):
                raise RuntimeError("Invalid planner credential record")
            try:
                kind, salt, digest = encoded.split("$")
                valid = kind == "scrypt" and len(bytes.fromhex(salt)) == 16 and len(bytes.fromhex(digest)) == 64
            except ValueError:
                valid = False
            if not valid:
                raise RuntimeError("Invalid planner password hash")
            password_hashes[name] = encoded
            roles[name] = role
        self.token = self.token or os.environ["INDOFLOW_API_TOKEN"]
        if not self.token or self.token == os.getenv("INDOFLOW_ADMIN_TOKEN"):
            raise RuntimeError("Planner API token must be nonempty and different from the administrator token")
        if not (Path(self.static.directory) / "index.html").is_file():
            raise RuntimeError("Build frontend/dist before starting the planner web application")
        self.users = password_hashes
        self.roles = roles
        self.ready = True

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            self.configure()
            return await self.backend(scope, receive, send)
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        self.configure()
        headers = Headers(scope=scope)
        request_id = str(uuid.uuid4())

        async def secure_send(message):
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                if "x-request-id" not in response_headers:
                    response_headers["X-Request-ID"] = request_id
                response_headers["Cache-Control"] = "no-store"
                response_headers["X-Content-Type-Options"] = "nosniff"
                response_headers["Referrer-Policy"] = "no-referrer"
                response_headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
                response_headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        async def reject(status, detail, challenge=False):
            response = JSONResponse({"detail": detail}, status_code=status,
                                    headers={"WWW-Authenticate": 'Basic realm="IndoFlow planners", charset="UTF-8"'}
                                    if challenge else ({"Retry-After": "60"} if status == 429 else None))
            await response(scope, receive, secure_send)

        if scope.get("scheme") != "https":
            return await reject(400, "HTTPS required")
        if headers.get("host") != urlsplit(self.origin).netloc:
            return await reject(400, "Unrecognized planner host")
        if headers.get("sec-fetch-site") == "cross-site":
            return await reject(403, "Cross-site requests are not allowed")
        try:
            scheme, encoded = headers.get("authorization", "").split(" ", 1)
            if scheme.lower() != "basic" or len(encoded) > 4096:
                raise ValueError
            username, password = base64.b64decode(encoded, validate=True).decode("utf-8").split(":", 1)
        except (ValueError, UnicodeError):
            return await reject(401, "Planner sign-in required", True)
        bucket = username if username in self.users else None
        now = time.monotonic()
        fingerprint = hmac.digest(self.credential_key, encoded.encode("ascii"), "sha256")
        cached = self.verified_credentials.get(username)
        if (username in self.users and cached and cached[0] > now
                and cached[2] == self.users[username]
                and hmac.compare_digest(cached[1], fingerprint)):
            return await self.serve_authenticated(scope, receive, secure_send, headers, reject, self.roles[username])
        attempt = self.login_attempts.setdefault(bucket, [now, 0, 0])
        if now - attempt[0] >= 60:
            attempt[0], attempt[1] = now, 0
        # Reserve before awaiting: parallel requests cannot bypass the verification cap.
        if attempt[1] + attempt[2] >= 5 or attempt[2] >= 2 or self.verifications_inflight >= 8:
            return await reject(429, "Too many sign-in attempts; retry after 60 seconds")
        attempt[2] += 1
        self.verifications_inflight += 1
        valid = False
        try:
            valid = await run_in_threadpool(verify_password, password, self.users.get(username, self.dummy_hash))
        finally:
            attempt[2] -= 1
            self.verifications_inflight -= 1
            if not valid or username not in self.users:
                attempt[1] += 1
        if not valid or username not in self.users:
            return await reject(401, "Planner sign-in required", True)
        self.verified_credentials[username] = (now + 60, fingerprint, self.users[username])
        return await self.serve_authenticated(scope, receive, secure_send, headers, reject, self.roles[username])

    async def serve_authenticated(self, scope, receive, secure_send, headers, reject, role):
        method, path = scope["method"], scope["path"]
        if path.startswith("/api/"):
            schedule_detail = method == "GET" and re.fullmatch(
                r"/api/(?:schedules/[A-Za-z0-9_-]{1,128}(?:/compare|/operations\.csv)?|published-schedules/[A-Za-z0-9_-]{1,80}/compare)",
                path,
            )
            if (method, path) not in PLANNER_ROUTES and not schedule_detail:
                return await reject(404, "Planner endpoint not found")
            if role == "reviewer" and method != "GET":
                return await reject(403, "Reviewer accounts have read-only access")
            if method == "POST" and (headers.get("origin") != self.origin
                                     or headers.get("content-type", "").split(";")[0].strip() != "application/json"):
                return await reject(403, "Same-origin JSON request required")
            forwarded = dict(scope)
            forwarded["headers"] = [(key, value) for key, value in scope["headers"]
                                    if key.lower() not in {b"authorization", b"cookie", b"x-indoflow-access"}]
            forwarded["headers"].append((b"authorization", f"Bearer {self.token}".encode()))

            async def send_catalog(message):
                if message["type"] == "http.response.start":
                    MutableHeaders(scope=message)["X-IndoFlow-Access"] = role
                await secure_send(message)

            return await self.backend(forwarded, receive, send_catalog if path == "/api/catalog" else secure_send)
        if method not in {"GET", "HEAD"}:
            return await reject(404, "Planner endpoint not found")
        return await self.static_app(scope, receive, secure_send)


app = PlannerWeb()


class TenantPlannerWeb:
    """Route approved public hosts to independent, private factory API processes."""

    def __init__(self, *, config_path=None, static_dir=None, transport=None):
        self.config_path = config_path
        self.static_dir = static_dir
        self.transport = transport
        self.sites = {}
        self.lifespan_app = Starlette(lifespan=self.lifespan)

    @asynccontextmanager
    async def lifespan(self, _app):
        path = Path(self.config_path or os.environ["INDOFLOW_PLANNER_TENANTS_FILE"])
        records = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(records, list) or not 1 <= len(records) <= 64:
            raise RuntimeError("Configure between 1 and 64 planner tenants")
        async with httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=30,
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            transport=self.transport,
        ) as client:
            sites = {}
            ports = set()
            tokens = set()
            for record in records:
                if not isinstance(record, dict) or record.keys() != {"origin", "api_port", "api_token", "users"}:
                    raise RuntimeError("Each planner tenant needs an origin, API port, API token and users")
                origin, port, token = record["origin"], record["api_port"], record["api_token"]
                if (not isinstance(origin, str) or type(port) is not int or not 1024 <= port <= 65535
                        or not isinstance(token, str) or not re.fullmatch(r"[!-~]{32,256}", token)):
                    raise RuntimeError("Invalid planner tenant origin, private API port or token")
                host = urlsplit(origin).netloc
                if host != host.lower() or host in sites or port in ports or token in tokens:
                    raise RuntimeError("Planner tenant hosts, private API ports and tokens must be distinct")
                site = PlannerWeb(
                    origin=origin, users=record["users"], token=token, static_dir=self.static_dir,
                    backend=TenantAPI(client, port),
                )
                site.configure()
                sites[host] = site
                ports.add(port)
                tokens.add(token)
            self.sites = sites
            try:
                yield
            finally:
                self.sites = {}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.lifespan_app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] == "http":
            hosts = Headers(scope=scope).getlist("host")
            site = self.sites.get(hosts[0]) if len(hosts) == 1 else None
            if site is None:
                response = JSONResponse(
                    {"detail": "Unrecognized planner host"}, status_code=400,
                    headers={"Cache-Control": "no-store"},
                )
                return await response(scope, receive, send)
            return await site(scope, receive, send)


class TenantAPI:
    """Forward only requests already accepted by the planner route allowlist."""

    def __init__(self, client, port):
        self.client = client
        self.base_url = f"http://127.0.0.1:{port}"

    async def __call__(self, scope, receive, send):
        request = Request(scope, receive)
        body = bytearray()
        if request.method == "POST":
            try:
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 65536:
                        response = JSONResponse({"detail": "Planner request is too large"}, status_code=413)
                        return await response(scope, receive, send)
                    body.extend(chunk)
            except ClientDisconnect:
                return
        headers = {
            key: value for key, value in request.headers.items()
            if key in {"authorization", "idempotency-key", "content-type"}
        }
        url = httpx.URL(self.base_url + scope["path"]).copy_with(query=scope["query_string"])
        forwarded = httpx.Request(request.method, url, content=bytes(body), headers=headers)
        try:
            result = await self.client.send(forwarded, stream=True)
        except httpx.RequestError:
            response = JSONResponse({"detail": "Factory API is unavailable"}, status_code=502)
            return await response(scope, receive, send)
        try:
            if 300 <= result.status_code < 400:
                response = JSONResponse({"detail": "Unexpected factory API response"}, status_code=502)
            else:
                response = StreamingResponse(
                    result.aiter_bytes(), status_code=result.status_code,
                    headers={
                        key: value for key, value in result.headers.items()
                        if key in {"content-type", "content-disposition", "x-request-id", "retry-after"}
                    },
                )
            await response(scope, receive, send)
        finally:
            await result.aclose()


multi_tenant_app = TenantPlannerWeb()
