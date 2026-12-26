"""Optional same-origin planner boundary. Run uvicorn planner_web:app behind TLS."""
from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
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

from admin_accounts import HEX_TOKEN, configured_accounts, named_actor
from erp_feed import MAX_ERP_CSV_BYTES
from main import app as api_app
from managed_identity import IAP_HEADER, IAPKeys, iap_subject
from solve_controls import solve_deadline_seconds

logger = logging.getLogger("indoflow.planner_web")

# The names main.py records on a planner decision as given; it records any other as "api-client".
ACCOUNT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}")

PLANNER_ROUTES = {
    ("GET", "/api/factory/metadata"),
    ("GET", "/api/factory/readiness"),
    ("GET", "/api/catalog"),
    ("GET", "/api/work-orders"),
    ("GET", "/api/stage-queue-history"),
    ("GET", "/api/resource-utilization"),
    ("GET", "/api/schedules"),
    ("GET", "/api/published-schedules"),
    ("GET", "/api/provenance/metrics"),
    ("GET", "/api/flow-board"),
    ("GET", "/api/exceptions"),
    ("GET", "/api/import/freshness"),
    ("POST", "/api/schedule/optimize"),
    ("POST", "/api/schedule/simulate"),
    ("POST", "/api/schedule/promise"),
    ("POST", "/api/schedule/objectives"),
    ("POST", "/api/schedule/replay"),
}

ADMIN_ROUTES = {
    ("GET", "/api/admin/schedule-dispatch"),
    ("GET", "/api/admin/schedule-replay-bundle"),
    ("POST", "/api/admin/schedule-dispatch"),
    ("GET", "/api/admin/schedule-dispatch/preview"),
    ("POST", "/api/admin/transport-preview"),
    ("POST", "/api/admin/work-order-lot-split"),
    ("GET", "/api/admin/work-order-transfers"),
    ("POST", "/api/admin/work-order-transfers"),
    ("GET", "/api/admin/quality/inspections"),
    ("POST", "/api/admin/quality/inspections"),
    ("POST", "/api/admin/quality/releases"),
    ("POST", "/api/admin/quality/transfer-receipts"),
    ("POST", "/api/admin/master-data-change"),
    ("POST", "/api/admin/execution-wip"),
    ("GET", "/api/admin/execution-adherence"),
    ("GET", "/api/admin/schedule-retention"),
    ("POST", "/api/admin/schedule-retention"),
    ("POST", "/api/admin/schedule-expiration"),
    ("POST", "/api/import/erp-csv"),
    ("POST", "/api/import/erp-csv/preview"),
    ("POST", "/api/import/erp-feed"),
    ("POST", "/api/import/erp-feed/preview"),
    ("POST", "/api/import/resources"),
    ("POST", "/api/import/production-events"),
    ("POST", "/api/import/calendar"),
    ("POST", "/api/import/calendar/preview"),
    ("POST", "/api/import/calendar/recurring"),
}
ADMIN_DETAIL_ROUTES = {
    "GET": re.compile(r"/api/import/batches/[A-Za-z0-9_-]{1,128}/rejections"),
    "PUT": re.compile(r"/api/schedules/[A-Za-z0-9_-]{1,128}/archive"),
}
CSV_ROUTES = {"/api/import/erp-csv", "/api/import/erp-csv/preview"}
LARGE_IMPORT_ROUTES = {
    *CSV_ROUTES, "/api/import/resources", "/api/import/production-events", "/api/import/calendar",
    "/api/import/calendar/preview", "/api/import/calendar/recurring",
}

# The frontend build puts an 8 character hash of the content in these names: a new release uses new names.
# A hash has a digit or a capital (all but about 1 in 1000), which a name such as my-settings.js has not.
HASHED_ASSET = re.compile(r"/assets/[^/]+-(?=[a-z_-]{0,7}[A-Z0-9])[A-Za-z0-9_-]{8}\.(?:js|css|woff2)")
COMPRESSIBLE_TYPES = {
    "application/javascript", "application/json", "image/svg+xml",
    "text/css", "text/csv", "text/html", "text/javascript", "text/plain",
}
MIN_COMPRESSED_BYTES = 1000


def accepts_gzip(headers: Headers) -> bool:
    for item in headers.get("accept-encoding", "").split(","):
        name, _, weight = item.partition(";")
        if name.strip().lower() == "gzip":
            return weight.replace(" ", "") not in {"q=0", "q=0.0", "q=0.00", "q=0.000"}
    return False


def compressing(send):
    """Gzip a successful text answer that states its length. A streamed answer passes through as it comes."""
    held, parts = None, []

    async def forward(message):
        nonlocal held
        if message["type"] == "http.response.start":
            headers = Headers(raw=message.get("headers", []))
            length = headers.get("content-length", "")
            if (message["status"] == 200 and length.isdigit() and int(length) >= MIN_COMPRESSED_BYTES
                    and headers.get("content-type", "").partition(";")[0].strip().lower() in COMPRESSIBLE_TYPES
                    and "content-encoding" not in headers):
                held = message
                return
        elif held is not None and message["type"] == "http.response.body":
            parts.append(message.get("body", b""))
            if message.get("more_body", False):
                return
            body = await run_in_threadpool(gzip.compress, b"".join(parts), 6)
            start, held = held, None
            response_headers = MutableHeaders(scope=start)
            response_headers["Content-Encoding"] = "gzip"
            response_headers["Content-Length"] = str(len(body))
            # These described the uncompressed bytes: no byte ranges of this copy, and only a weak ETag.
            del response_headers["Accept-Ranges"]
            etag = response_headers.get("etag")
            if etag and not etag.startswith("W/"):
                response_headers["ETag"] = f"W/{etag}"
            await send(start)
            message = {"type": "http.response.body", "body": body}
        await send(message)

    return forward


# How many requests may wait, without a place under the sign-in limits, for one password check.
MAX_WAITING_SIGN_INS = 16


@dataclass
class PasswordCheck:
    """One password check under way, shared by requests that send the same credential."""
    encoded: str
    answer: asyncio.Future
    waiting: int = 0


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
    def __init__(self, *, origin=None, users=None, token=None, admin_tokens=None, static_dir=None,
                 backend=api_app, iap_audience=None, iap_keys=None, load_iap_env=False, reviewer_token=None):
        self.origin = origin
        self.users = users
        self.token = token
        # Optional read-only backend credential for reviewer sessions; the API refuses it on writes.
        self.reviewer_token = reviewer_token
        self.admin_tokens = admin_tokens
        self.iap_audience = iap_audience
        self.iap_keys = iap_keys
        self.load_iap_env = load_iap_env
        self.workspace_links: dict[str, tuple[str, ...]] = {}
        self.workspace_destination = False
        self.backend = backend
        self.static = StaticFiles(directory=static_dir or Path(__file__).parent / "frontend" / "dist",
                                  html=True, check_dir=False)
        self.static_app = ExceptionMiddleware(self.static)
        self.ready = False
        # At most one record per configured account plus one shared unknown-user bucket.
        self.login_attempts = {}
        self.verifications_inflight = 0
        # By credential fingerprint. A page's parallel requests wait for one check instead of each
        # running its own and being refused by the limit of two.
        self.password_checks: dict[bytes, PasswordCheck] = {}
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
        if self.load_iap_env:
            self.iap_audience = os.getenv("INDOFLOW_IAP_AUDIENCE") or None
            accounts_path = os.getenv("INDOFLOW_IAP_ACCOUNTS_FILE") or None
            if bool(self.iap_audience) != bool(accounts_path) or (
                accounts_path and os.getenv("INDOFLOW_PLANNER_USERS_FILE")
            ):
                raise RuntimeError("Set both IAP options and remove the Basic users file setting for managed sign-in")
            if accounts_path:
                self.users = json.loads(Path(accounts_path).read_text(encoding="utf-8"))
        if self.iap_audience is not None and (
            not isinstance(self.iap_audience, str) or not re.fullmatch(r"/[!-~]{1,511}", self.iap_audience)
        ):
            raise RuntimeError("Invalid IAP audience")
        if self.users is None and self.iap_audience is None:
            self.users = json.loads(Path(os.environ["INDOFLOW_PLANNER_USERS_FILE"]).read_text(encoding="utf-8"))
        if not isinstance(self.users, dict) or not self.users:
            raise RuntimeError("Configure an explicit nonempty planner account map")
        password_hashes = {}
        roles = {}
        subjects = {}
        for name, account in self.users.items():
            if not isinstance(name, str) or not name or not name.isprintable():
                raise RuntimeError(f"Invalid planner account name {name!r}")
            if not ACCOUNT_NAME.fullmatch(name):
                # Sign-in still works; one unusual name must not keep every workspace offline.
                logger.warning(
                    "Planner account %r on %s: decisions will be recorded without this name. Use up to 64 letters, "
                    "digits, dots, hyphens, underscores or @, starting with a letter or digit", name, self.origin,
                )
            if self.iap_audience is not None:
                if (not isinstance(account, dict) or account.keys() != {"subject", "role"}
                        or account["role"] not in ("planner", "reviewer", "admin")):
                    raise RuntimeError("Invalid managed planner account")
                subject = account["subject"]
                if not isinstance(subject, str) or not re.fullmatch(r"[!-~]{1,255}", subject) or subject in subjects:
                    raise RuntimeError("Managed planner subjects must be distinct and nonempty")
                subjects[subject] = name
                roles[name] = account["role"]
                continue
            role, encoded = "planner", account
            if isinstance(account, dict) and account.keys() == {"password_hash", "role"}:
                encoded, role = account["password_hash"], account["role"]
            if not isinstance(encoded, str) or role not in ("planner", "reviewer", "admin"):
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
        if self.reviewer_token is None and self.backend is api_app:
            self.reviewer_token = os.getenv("INDOFLOW_REVIEWER_TOKEN") or None
        if self.reviewer_token is not None and (
            not isinstance(self.reviewer_token, str) or not re.fullmatch(r"[!-~]{32,256}", self.reviewer_token)
            or self.reviewer_token in {self.token, os.getenv("INDOFLOW_ADMIN_TOKEN")}
        ):
            raise RuntimeError("The reviewer API token must be 32 to 256 characters and distinct from other tokens")
        admin_ids = {name for name, role in roles.items() if role == "admin"}
        if self.admin_tokens is None:
            path = os.getenv("INDOFLOW_BROWSER_ADMIN_TOKENS_FILE")
            self.admin_tokens = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
        if (not isinstance(self.admin_tokens, dict) or self.admin_tokens.keys() != admin_ids
                or any(not isinstance(token, str) or not HEX_TOKEN.fullmatch(token)
                       or token in {self.token, os.getenv("INDOFLOW_ADMIN_TOKEN")}
                       for token in self.admin_tokens.values())
                or len(set(self.admin_tokens.values())) != len(admin_ids)):
            raise RuntimeError("Every browser administrator needs a distinct named API token")
        if admin_ids and self.backend is api_app:
            accounts = configured_accounts()
            if any(named_actor(token, accounts) != name for name, token in self.admin_tokens.items()):
                raise RuntimeError("Browser administrator tokens must match their named API accounts")
        if not (Path(self.static.directory) / "index.html").is_file():
            raise RuntimeError("Build frontend/dist before starting the planner web application")
        self.users = password_hashes
        self.roles = roles
        if "reviewer" in roles.values() and not self.reviewer_token:
            logger.warning(
                "Reviewer accounts for %s use the planner API token; set a reviewer token so the API "
                "also enforces read-only access", self.origin,
            )
        self.subjects = subjects
        if self.iap_audience is not None and self.iap_keys is None:
            self.iap_keys = IAPKeys()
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
                # Factory data and the page itself are never kept. A hashed build file is the same forever.
                keep = message["status"] in (200, 304) and HASHED_ASSET.fullmatch(scope["path"])
                response_headers["Cache-Control"] = "private, max-age=31536000, immutable" if keep else "no-store"
                if keep or "content-encoding" in response_headers:
                    response_headers.add_vary_header("Accept-Encoding")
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
        if headers.getlist("host") != [urlsplit(self.origin).netloc]:
            return await reject(400, "Unrecognized planner host")
        page_navigation = (
            scope["method"] == "GET" and headers.get("sec-fetch-mode") == "navigate"
            and headers.get("sec-fetch-dest") == "document" and (
                (self.workspace_destination and scope["path"] == "/" and headers.get("sec-fetch-user") == "?1")
                or (self.iap_audience is not None and scope["path"] in {"/", "/admin", "/admin/"})
            )
        )
        if headers.get("sec-fetch-site") == "cross-site" and not page_navigation:
            return await reject(403, "Cross-site requests are not allowed")
        if self.iap_audience is not None:
            assertions = headers.getlist(IAP_HEADER)
            subject = await iap_subject(assertions[0], self.iap_audience, self.iap_keys) if len(assertions) == 1 else None
            username = self.subjects.get(subject)
            if username is None:
                return await reject(401, "Approved managed sign-in required")
            return await self.serve_authenticated(scope, receive, secure_send, headers, reject, username)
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
            return await self.serve_authenticated(scope, receive, secure_send, headers, reject, username)
        attempt = self.login_attempts.setdefault(bucket, [now, 0, 0])
        if now - attempt[0] >= 60:
            attempt[0], attempt[1] = now, 0
        # A request takes a place under the limits whenever one is free, also when it only waits for
        # another request's check, so wrong passwords are counted as if each had been checked. Without a
        # place it can only wait for the same credential, and learns nothing unless that one is right.
        limited = attempt[1] + attempt[2] >= 5 or attempt[2] >= 2 or self.verifications_inflight >= 8
        check = self.password_checks.get(fingerprint)
        if limited and (check is None or check.waiting >= MAX_WAITING_SIGN_INS):
            return await reject(429, "Too many sign-in attempts; retry after 60 seconds")
        own_check = check is None
        if own_check:
            check = self.password_checks[fingerprint] = PasswordCheck(
                self.users.get(username, self.dummy_hash), asyncio.get_running_loop().create_future(),
            )
        # Reserve before awaiting: parallel requests cannot bypass the verification cap.
        if limited:
            check.waiting += 1
        else:
            attempt[2] += 1
            self.verifications_inflight += 1
        valid = False
        try:
            if own_check:
                valid = await run_in_threadpool(verify_password, password, check.encoded)
            else:
                valid = await asyncio.shield(check.answer)
            # The account may have been removed or given a new password while this request waited.
            valid = valid and self.users.get(username) == check.encoded
        finally:
            if own_check:
                del self.password_checks[fingerprint]
                check.answer.set_result(valid)
            if not limited:
                attempt[2] -= 1
                self.verifications_inflight -= 1
                if not valid:
                    attempt[1] += 1
        if not valid:
            if limited:
                return await reject(429, "Too many sign-in attempts; retry after 60 seconds")
            return await reject(401, "Planner sign-in required", True)
        self.verified_credentials[username] = (now + 60, fingerprint, check.encoded)
        return await self.serve_authenticated(scope, receive, secure_send, headers, reject, username)

    async def serve_authenticated(self, scope, receive, secure_send, headers, reject, username):
        method, path = scope["method"], scope["path"]
        role = self.roles[username]
        # Compression can leak a secret when an attacker picks text in the same answer (BREACH). A link on
        # another page chooses a query string, so those stay plain. A POST needs this origin.
        if accepts_gzip(headers) and (method == "POST" or (method == "GET" and not scope["query_string"])):
            secure_send = compressing(secure_send)
        if (method, path) == ("GET", "/api/workspaces"):
            response = JSONResponse({"destinations": self.workspace_links.get(username, ())})
            return await response(scope, receive, secure_send)
        if path.startswith("/api/"):
            detail_pattern = ADMIN_DETAIL_ROUTES.get(method)
            admin_route = (method, path) in ADMIN_ROUTES or bool(detail_pattern and detail_pattern.fullmatch(path))
            schedule_detail = (method == "GET" and re.fullmatch(
                r"/api/(?:schedules/[A-Za-z0-9_-]{1,128}(?:/compare|/operations\.csv|/decisions)?"
                r"|published-schedules/[A-Za-z0-9_-]{1,80}/compare"
                r"|work-orders/[A-Za-z0-9_.~-]{1,40}/traceability)",
                path,
            )) or (method == "POST" and re.fullmatch(r"/api/schedules/[A-Za-z0-9_-]{1,128}/decisions", path))
            if admin_route and role != "admin":
                return await reject(404, "Planner endpoint not found")
            if not admin_route and (method, path) not in PLANNER_ROUTES and not schedule_detail:
                return await reject(404, "Planner endpoint not found")
            if role != "planner" and method != "GET" and not admin_route:
                message = ("Reviewer accounts have read-only access" if role == "reviewer"
                           else "Administrator accounts cannot change planner schedules")
                return await reject(403, message)
            expected_type = "text/csv" if path in CSV_ROUTES else "application/json"
            if method in {"POST", "PUT"} and (headers.getlist("origin") != [self.origin]
                                             or len(headers.getlist("content-type")) != 1
                                             or headers["content-type"].split(";")[0].strip() != expected_type):
                return await reject(403, f"Same-origin {expected_type} request required")
            forwarded = dict(scope)
            forwarded["headers"] = [
                (key, value) for key, value in scope["headers"]
                if key.lower() not in {
                    b"authorization", b"cookie", b"x-indoflow-access", b"x-indoflow-user", IAP_HEADER.encode(),
                }
                and not key.lower().startswith(b"x-goog-authenticated-user-")
            ]
            if admin_route:
                token = self.admin_tokens[username]
            elif role == "reviewer" and self.reviewer_token:
                token = self.reviewer_token
            else:
                token = self.token
            forwarded["headers"].append((b"authorization", f"Bearer {token}".encode()))
            # The signed-in name, set only here, labels planner decisions in the API.
            forwarded["headers"].append((b"x-indoflow-user", username.encode()))

            async def send_catalog(message):
                if message["type"] == "http.response.start":
                    response_headers = MutableHeaders(scope=message)
                    response_headers["X-IndoFlow-Access"] = role
                    if path == "/api/catalog":
                        response_headers["X-IndoFlow-Workspace-Links"] = "yes" if self.workspace_links.get(username) else "no"
                await secure_send(message)

            return await self.backend(forwarded, receive, send_catalog if path == "/api/catalog" else secure_send)
        if method not in {"GET", "HEAD"}:
            return await reject(404, "Planner endpoint not found")
        if path in {"/admin", "/admin/"}:
            if role != "admin":
                return await reject(404, "Planner endpoint not found")
            scope = {**scope, "path": "/", "raw_path": b"/"}
        return await self.static_app(scope, receive, secure_send)


app = PlannerWeb(load_iap_env=True)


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
        # A solve may use its whole deadline before answering, so wait longer than that.
        timeout = max(30.0, solve_deadline_seconds() + 10)
        async with httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=timeout,
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            transport=self.transport,
        ) as client:
            sites = {}
            links_by_origin = {}
            ports = set()
            tokens = set()
            audiences = set()
            iap_keys = IAPKeys()
            for record in records:
                required = {"origin", "api_port", "api_token", "users"}
                optional = {"admin_tokens", "workspace_links", "iap_audience", "reviewer_api_token"}
                if not isinstance(record, dict) or record.keys() - optional != required:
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
                    admin_tokens=record.get("admin_tokens", {}), backend=TenantAPI(client, port),
                    iap_audience=record.get("iap_audience"), iap_keys=iap_keys,
                    reviewer_token=record.get("reviewer_api_token"),
                )
                site.configure()
                if site.iap_audience is not None:
                    if site.iap_audience in audiences:
                        raise RuntimeError("Managed sign-in audiences must be distinct across workspaces")
                    audiences.add(site.iap_audience)
                site_tokens = {token, *site.admin_tokens.values(), *([site.reviewer_token] if site.reviewer_token else [])}
                if tokens & site_tokens:
                    raise RuntimeError("Planner and administrator tokens must be distinct across workspaces")
                sites[host] = site
                links_by_origin[origin] = record.get("workspace_links", {})
                ports.add(port)
                tokens.update(site_tokens)
            for site in sites.values():
                links = links_by_origin[site.origin]
                if not isinstance(links, dict) or links.keys() - site.roles.keys():
                    raise RuntimeError("Workspace links must be keyed by local account name")
                for account, destinations in links.items():
                    if (not isinstance(destinations, list) or len(destinations) >= len(sites)
                            or any(not isinstance(origin, str) or origin == site.origin
                                   or origin not in links_by_origin
                                   or not re.fullmatch(r"https://[a-z0-9.-]+(?::[1-9][0-9]{0,4})?", origin)
                                   or urlsplit(origin).port == 443 for origin in destinations)
                            or len(set(destinations)) != len(destinations)):
                        raise RuntimeError("Workspace links must be distinct registered destination origins")
                    site.workspace_links[account] = tuple(destinations)
                    for origin in destinations:
                        sites[urlsplit(origin).netloc].workspace_destination = True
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
        if request.method in {"POST", "PUT"}:
            limit = MAX_ERP_CSV_BYTES if scope["path"] in LARGE_IMPORT_ROUTES else 65536
            try:
                async for chunk in request.stream():
                    if len(body) + len(chunk) > limit:
                        response = JSONResponse({"detail": "Planner request is too large"}, status_code=413)
                        return await response(scope, receive, send)
                    body.extend(chunk)
            except ClientDisconnect:
                return
        headers = {
            key: value for key, value in request.headers.items()
            if key in {"authorization", "idempotency-key", "content-type", "x-source-timestamp", "x-indoflow-user"}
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
                passed = {"content-type", "content-disposition", "x-request-id", "retry-after"}
                if "content-encoding" not in result.headers:
                    passed.add("content-length")  # keeps a complete answer complete, so it can be compressed
                response = StreamingResponse(
                    result.aiter_bytes(), status_code=result.status_code,
                    headers={key: value for key, value in result.headers.items() if key in passed},
                )
            await response(scope, receive, send)
        finally:
            await result.aclose()


multi_tenant_app = TenantPlannerWeb()
