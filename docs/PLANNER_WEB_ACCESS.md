# Optional authenticated planner web entrypoint

`planner_web:app` serves the built frontend and an exact list of planner API routes on one HTTPS origin. It does not change `main:app` or the standalone API contract. It is an optional application boundary, not a deployed service.

## Access model

Only named users present in an operator-owned JSON file can sign in. Each user has a unique long password, stored as a salted scrypt hash. The browser uses its native HTTP Basic sign-in dialog. Missing or wrong credentials receive 401. Authentication protects both the UI assets and APIs. This small access model has no MFA or self-service account recovery. Choose a managed identity gateway if those are required.

Basic authentication is cached by the browser and has no reliable application logout. Use a dedicated browser profile, close the full browser session after use, and do not use shared profiles. Remove a user from the file and restart all workers to revoke access. Never put passwords, the users file, or tokens in Git, frontend environment variables, URLs, or build assets.

The `planner` role reads factory data and can optimize, simulate, and replay schedules. The `reviewer` role reads the same factory data and can open and download saved schedules. The gateway rejects schedule write requests from a reviewer, and the browser shows read-only controls. Both roles operate within the configured factory. Change an account's role in the file and restart all workers to update access.

The boundary accepts GET catalog, factory/metadata, work-orders, schedules, individual schedule details, provenance/metrics, flow-board and import/freshness, and POST schedule/optimize, schedule/simulate and schedule/replay. It blocks seed, imports, import row diagnostics, API docs and all unlisted API methods/paths. It injects the planner bearer token only inside the server. It does not forward the user's password or cookies to the API. It preserves the solve Idempotency-Key and the API response request ID. The administrator token must be different. POST requires an exact configured Origin and JSON content type; missing Origin, cross-site requests and form submissions are rejected. Browser responses use no-store, frame blocking and HSTS.

Each worker limits failed password checks to five per minute for each configured account and one shared unknown-account bucket. It permits two active checks per bucket and eight per worker. A successful login stores a keyed credential fingerprint for 60 seconds, with at most one entry per configured account. This lets normal browser asset and API requests proceed without repeating the expensive password check. Wrong credentials cannot use that cache. Limits are local to each worker; proxy limits are still required across workers.

## Operator setup (not executed as deployment)

1. Build the frontend with `npm ci` and `npm run build` in `frontend`. Apply the normal database migrations and configure the existing production PostgreSQL settings and separate API/admin tokens.
2. Generate one hash per approved account. From the repository use `.venv/Scripts/python.exe -c "from getpass import getpass; from planner_web import password_hash; print(password_hash(getpass('New account password: ')))"`. This prints only a salted hash. Use a long randomly generated password and send it through your approved private credential channel.
3. Create a JSON object outside the repository and web root. Map each approved username to an object with `password_hash` and `role`. Use `planner` or `reviewer` for the role. Existing username-to-hash entries still grant planner access. Limit read access to the service account and operators.
4. Set `INDOFLOW_PLANNER_USERS_FILE` to its absolute path and `INDOFLOW_PLANNER_ORIGIN` to the public origin, such as `https://planner.example.invalid` with no trailing slash. Set `APP_ENV=production`, `DATABASE_URL`, `INDOFLOW_API_TOKEN`, and `INDOFLOW_ADMIN_TOKEN` as for the API. Invalid or absent access configuration and a missing UI build fail startup.
5. Run `uvicorn planner_web:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1` behind a TLS reverse proxy on that machine. Preserve the original Host and set trusted `X-Forwarded-Proto: https`. Restrict forwarded-header trust to the actual proxy IP, and keep the backend port private. Plain HTTP requests to the application are rejected. Redirect public HTTP to HTTPS at the proxy.
6. Set proxy request-size and connection limits and login rate limits before public access. Password verification has a deliberate CPU/memory cost. Do not log Authorization headers. Keep standalone `main:app` private if it is also run for integrations; it is not the browser entrypoint.

## Multiple customer workspaces

`planner_web:multi_tenant_app` serves multiple HTTPS hostnames from one frontend build. Set `INDOFLOW_PLANNER_TENANTS_FILE` to a restricted JSON file outside the repository and web root. Supply 1 to 64 records. Each record has `origin`, `api_port`, `api_token`, and `users`. Use a distinct lowercase hostname, private port, and API token for each record. The `users` value has the same account and role format as the single-factory users file. Startup fails if any workspace has invalid access settings.

Run a private `main:app` instance for each workspace. Give each instance its own database, database account, and planner API token. Bind each instance to `127.0.0.1` at its assigned port. Use the exact same site token in its gateway entry and backend configuration. The gateway picks the workspace from the HTTPS Host header and rejects requests to unknown hosts. Each workspace checks its own credentials and request origin. The gateway controls planner and reviewer traffic. Keep administrator access for each backend on the trusted operator network.

Verify all workspace hostnames, approved accounts and database assignments through the intended ingress before granting users access.

## Verification

`python -m pytest tests/test_planner_web.py -q` checks correct/wrong/unknown users, protected HTML, server-only bearer injection, cookie removal, solve idempotency header passthrough, the API allowlist, Origin/JSON rejection, cross-site and host rejection, HTTPS, blocked docs, bounded failed-login throttling, concurrent authenticated browser requests, and credential cache expiry. If `frontend/dist` exists it also checks the real built HTML/assets and real planner APIs against the test fixture database. A missing build skips only that integration test.

A local Edge run in production mode used HTTPS, PostgreSQL 16.16, synthetic records and a temporary named user. It verified the anonymous challenge, authenticated board and data reads, an optimization, saved schedule history, metric definitions and disabled access to seed. The actual ingress and intended factory accounts require verification before release.

Before release, verify the real TLS proxy, rate limits, each approved account and role, denied account access, same-origin planner solve requests, denied reviewer and cross-origin writes, and revoke/restart behavior. Use the separate administrator API for plant-data administration.

An isolated Edge check with local HTTPS and synthetic SQLite data verified that a planner could run an optimization, a reviewer could read the saved result, and the gateway denied an authenticated reviewer POST.
