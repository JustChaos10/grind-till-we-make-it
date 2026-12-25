# Optional authenticated planner web entrypoint

`planner_web:app` serves the built frontend and an exact list of planner API routes on one HTTPS origin. It does not change `main:app` or the standalone API contract. It is an optional application boundary, not a deployed service.

## Access model

Only named users present in an operator-owned JSON file can sign in. An account name starts with a letter or digit and has at most 64 letters, digits, dots, hyphens, underscores or `@`; planner decisions are recorded under that name. An account with any other name can still sign in, but the gateway logs a warning at startup and decisions are recorded without the name. Choose HTTP Basic or Google Identity-Aware Proxy (IAP) for each workspace. With Basic, each user has a unique long password, stored as a salted scrypt hash. The browser uses its native sign-in dialog. Authentication protects both the UI assets and APIs.

Basic authentication is cached by the browser and has no reliable application logout. Use a dedicated browser profile, close the full browser session after use, and do not use shared profiles. Remove a user from the file and restart all workers to revoke access. Never put passwords, the users file, or tokens in Git, frontend environment variables, URLs, or build assets.

The `planner` role reads factory data and can optimize, simulate, and replay schedules. The `reviewer` role reads the same factory data and can open and download saved schedules. The `admin` role opens `/admin` to preview and apply ERP, resource and calendar imports, review rejected rows, and archive or restore schedules. Admin accounts can read planning data. Give an operator who also needs to optimize a separate named planner account. Change an account's role in the file and restart all workers to update access.

The boundary forwards only allowlisted API methods and paths. It adds the planner token for planning routes and the signed-in administrator's named token for administrative routes. Both credentials stay on the server. The gateway drops browser credentials and cookies before forwarding and preserves solve idempotency keys and API request IDs. Browser writes require the configured Origin and the endpoint's JSON or CSV content type. Seed and API documentation stay private. Browser responses use no-store, frame blocking and HSTS. The one exception is the build files under `/assets/`, whose names contain a hash of their content: the browser may keep those for a year (`private, immutable`). The page itself is never kept, so a new release is picked up at once. Do not put files under `frontend/public/assets`: they would keep their names across releases. Text answers of known length are gzip-compressed for browsers that accept it. Streamed answers and GET requests with a query string are sent uncompressed, so that a link on another page cannot put chosen text into a compressed answer.

Each worker limits failed password checks to five per minute for each configured account and one shared unknown-account bucket. It permits two active checks per bucket and eight per worker. A successful login stores a keyed credential fingerprint for 60 seconds, with at most one entry per configured account. This lets normal browser asset and API requests proceed without repeating the expensive password check. Wrong credentials cannot use that cache. Limits are local to each worker; proxy limits are still required across workers.

## Operator setup (not executed as deployment)

1. Build the frontend with `npm ci` and `npm run build` in `frontend`. Apply the normal database migrations and configure the existing production PostgreSQL settings and separate API/admin tokens.
2. Generate one hash per approved account. From the repository use `.venv/Scripts/python.exe -c "from getpass import getpass; from planner_web import password_hash; print(password_hash(getpass('New account password: ')))"`. This prints only a salted hash. Use a long randomly generated password and send it through your approved private credential channel.
3. Create a JSON object outside the repository and web root. Map each approved username to an object with `password_hash` and `role`. Use `planner`, `reviewer`, or `admin` for the role. Existing username-to-hash entries still grant planner access. Limit read access to the service account and operators. To enable browser administration, set `INDOFLOW_BROWSER_ADMIN_TOKENS_FILE` to a restricted JSON object mapping each `admin` username to its own 64-character lowercase hexadecimal API token. Register the SHA-256 digest for each of those tokens and the same username in the backend's `INDOFLOW_ADMIN_USERS_FILE`.
4. Set `INDOFLOW_PLANNER_USERS_FILE` to its absolute path and `INDOFLOW_PLANNER_ORIGIN` to the public origin, such as `https://planner.example.invalid` with no trailing slash. Set `APP_ENV=production`, `DATABASE_URL`, `INDOFLOW_API_TOKEN`, and `INDOFLOW_ADMIN_TOKEN` as for the API. Invalid or absent access configuration and a missing UI build fail startup.

   Optionally set `INDOFLOW_REVIEWER_TOKEN` to a separate 32–256 character token on both the gateway and the API. The gateway then sends it for reviewer sessions, and the API refuses it on optimize, simulate and replay. The read-only rule then holds even for a request that bypasses the gateway. Without it, reviewers use the planner token and the gateway alone enforces read-only access.
5. Run `uvicorn planner_web:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1` behind a TLS reverse proxy on that machine. Preserve the original Host and set trusted `X-Forwarded-Proto: https`. Restrict forwarded-header trust to the actual proxy IP, and keep the backend port private. Plain HTTP requests to the application are rejected. Redirect public HTTP to HTTPS at the proxy.
6. Set proxy request-size and connection limits and login rate limits before public access. Password verification has a deliberate CPU/memory cost. Do not log Authorization headers. Keep standalone `main:app` private if it is also run for integrations; it is not the browser entrypoint.

## Multiple customer workspaces

`planner_web:multi_tenant_app` serves multiple HTTPS hostnames from one frontend build. Set `INDOFLOW_PLANNER_TENANTS_FILE` to a restricted JSON file outside the repository and web root. Supply 1 to 64 records. Each record has `origin`, `api_port`, `api_token`, and `users`, and may add `reviewer_api_token` (the value of that workspace API's `INDOFLOW_REVIEWER_TOKEN`). Use a distinct lowercase hostname, private port, and API token for each record. The `users` value has the same account and role format as the single-factory users file. Startup fails if any workspace has invalid access settings.

Run a private `main:app` instance for each workspace. Give each instance its own database, database account, and planner API token. Bind each instance to `127.0.0.1` at its assigned port. Use the exact same site token in its gateway entry and backend configuration. The gateway picks the workspace from the HTTPS Host header and rejects requests to unknown hosts. The gateway waits 10 seconds longer than `INDOFLOW_SOLVE_DEADLINE_SECONDS` for a workspace API, and at least 30 seconds. If any workspace API raises that setting, set it on the gateway too, to the largest value in use. Each workspace checks its own credentials and request origin. A workspace with browser administrators must also supply `admin_tokens` in its tenant record. Register those named tokens with its own backend. Each token must be unique across the gateway.

To add a workspace without editing these files by hand, run the operator command `provision_workspace.py` on the gateway host:

```powershell
python provision_workspace.py --tenants-file D:\indoflow-secrets\tenants.json --out-dir D:\indoflow-secrets `
  --origin https://south.factory.example --database-url "postgresql+asyncpg://south@db/south" `
  --user alex:admin --user sam:planner --user rita:reviewer
```

It generates the API, reviewer and administrator tokens and a long one-time password for each user, picks the next free private port from 8101, and runs the gateway's own startup checks on the result before writing anything. It then updates the tenants file atomically and writes `<host>.env` (settings for that workspace's `main:app`), `<host>.admins.json` and `<host>.credentials.json`. It never prints a secret, refuses to overwrite existing files, and refuses paths inside the repository. Add `--iap-audience` and give users as `name:role:subject` for Google IAP sign-in. Hand each person their credential through a secure channel, delete the credentials file, start the workspace API with its env file, and restart the gateway. The command is offline: it creates no database and contacts no service.

Check that the gateway's service account can still read the tenants file before restarting. On Linux, an existing file keeps its owner, group and mode, except that access for other users is removed. If the command cannot keep the ownership (for example, it was run without root on a file another account owns), it prints a warning with the owner, group and mode to restore. A newly created file is readable only by the account that ran the command, so grant the gateway account access before its first start. On Windows the replaced file takes its folder's permissions, so grant the gateway account read access on the folder, not on the file.

To show **Switch workspace** on the planner dashboard, add `workspace_links` to the source workspace record. Map each approved local username to a list of distinct destination origins from this file. For example, `"workspace_links": {"alex": ["https://south.factory.example"]}` makes the South workspace available from Alex's current dashboard. Each destination applies its own sign-in and account role. Verify all workspace hostnames, approved accounts and database assignments through the intended ingress before granting users access.

## Managed sign-in

In IAP mode, the gateway accepts a signed Google assertion for the exact workspace audience. It matches the signed subject to the local account file, then uses the local role and named API credential. Google manages sign-in, MFA and account recovery under the factory's Google identity policies. [Google IAP signed headers](https://docs.cloud.google.com/iap/docs/signed-headers-howto)

For a single workspace, set `INDOFLOW_IAP_AUDIENCE` to the IAP resource's signed-header audience and `INDOFLOW_IAP_ACCOUNTS_FILE` to a restricted JSON file. Remove `INDOFLOW_PLANNER_USERS_FILE` from that service's settings. In the accounts file, use entries such as `"alex": {"subject": "accounts.google.com:123456789", "role": "reviewer"}`. Use the verified subject assigned to the approved identity. Keep the normal origin, API token and named admin token settings.

For multiple workspaces, set `iap_audience` on each managed workspace record and use the same subject-and-role records in its `users` field. Use a distinct audience for each managed workspace. Grant approved users access to the corresponding IAP resource. Confirm that the gateway can reach Google's signing-key endpoint and keep the private API behind the existing gateway boundary.

Factory acceptance must verify a fresh sign-in, MFA, account recovery, revocation, a linked workspace transition, and the expected permissions for each role through the factory HTTPS entry point.

## Verification

`python -m pytest tests/test_planner_web.py -q` checks correct/wrong/unknown users, protected HTML, server-only bearer injection, cookie removal, solve idempotency header passthrough, the API allowlist, Origin/JSON rejection, cross-site and host rejection, HTTPS, blocked docs, bounded failed-login throttling, concurrent authenticated browser requests, and credential cache expiry. If `frontend/dist` exists it also checks the real built HTML/assets and real planner APIs against the test fixture database. A missing build skips only that integration test.

A local Edge run in production mode used HTTPS, PostgreSQL 16.16, synthetic records and a temporary named user. It verified the anonymous challenge, authenticated board and data reads, an optimization, saved schedule history, metric definitions and disabled access to seed. The actual ingress and intended factory accounts require verification before release.

Before release, verify the real TLS proxy, rate limits, each approved account and role, denied account access, same-origin planner solve and browser admin requests, denied reviewer and cross-origin writes, and revoke/restart behavior.

An isolated Edge check with local HTTPS and synthetic SQLite data verified that a planner could run an optimization, a reviewer could read the saved result, and the gateway denied an authenticated reviewer POST.
