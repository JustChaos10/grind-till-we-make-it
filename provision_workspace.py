"""Provision one more customer workspace for the multi-tenant planner gateway.

Operator-run, offline. It generates every credential, validates the result with
the gateway's own configuration checks, and only then writes:

- the updated tenants file (``INDOFLOW_PLANNER_TENANTS_FILE``), atomically;
- ``<host>.env`` for the workspace's private ``main:app`` instance;
- ``<host>.admins.json``, the backend's named administrator fingerprints;
- ``<host>.credentials.json``, the one-time passwords and tokens to hand over.

Nothing is sent anywhere, and no secret is printed. Secrets are never written
inside this repository.
"""

import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
from urllib.parse import urlsplit

REPOSITORY = Path(__file__).resolve().parent
FIRST_PORT = 8101
ROLES = ("planner", "reviewer", "admin")
ORIGIN = re.compile(r"https://[a-z0-9.-]+(?::[1-9][0-9]{0,4})?")


class ProvisionError(ValueError):
    pass


def _outside_repository(path: Path, what: str) -> Path:
    resolved = path.resolve()
    if resolved == REPOSITORY or REPOSITORY in resolved.parents:
        raise ProvisionError(f"Keep the {what} outside the repository: {resolved}")
    return resolved


def _parse_users(specs: list[str], iap: bool) -> list[tuple[str, str, str | None]]:
    users = []
    for spec in specs:
        parts = spec.split(":", 2 if iap else 1)
        if len(parts) != (3 if iap else 2) or parts[1] not in ROLES:
            expected = "name:role:subject" if iap else "name:role"
            raise ProvisionError(f"Give each user as {expected} with role planner, reviewer or admin: {spec}")
        name = parts[0]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
            raise ProvisionError(f"Invalid account name: {name}")
        users.append((name, parts[1], parts[2] if iap else None))
    names = [name for name, _, _ in users]
    if not users or len(set(names)) != len(names):
        raise ProvisionError("Give at least one user, each with a distinct name")
    return users


def build_workspace(records: list, origin: str, users, *, port: int | None = None,
                    iap_audience: str | None = None) -> tuple[dict, dict]:
    """Return the new tenant record and the one-time credentials. Pure apart from randomness."""
    from planner_web import password_hash

    if not ORIGIN.fullmatch(origin) or urlsplit(origin).port == 443:
        raise ProvisionError("The origin must look like https://factory.example, in lowercase")
    if any(record.get("origin") == origin for record in records):
        raise ProvisionError(f"A workspace for {origin} already exists")
    used_ports = {record.get("api_port") for record in records}
    if port is None:
        port = next(candidate for candidate in range(FIRST_PORT, 65536) if candidate not in used_ports)
    elif not 1024 <= port <= 65535 or port in used_ports:
        raise ProvisionError(f"Port {port} is invalid or already assigned")
    credentials: dict = {"origin": origin, "api_port": port, "passwords": {}, "admin_tokens": {}}
    accounts = {}
    for name, role, subject in users:
        if iap_audience is not None:
            accounts[name] = {"subject": subject, "role": role}
        else:
            password = secrets.token_urlsafe(18)
            credentials["passwords"][name] = password
            accounts[name] = {"password_hash": password_hash(password), "role": role}
        if role == "admin":
            credentials["admin_tokens"][name] = secrets.token_hex(32)
    record = {
        "origin": origin,
        "api_port": port,
        "api_token": secrets.token_urlsafe(48),
        "reviewer_api_token": secrets.token_urlsafe(48),
        "users": accounts,
    }
    if credentials["admin_tokens"]:
        record["admin_tokens"] = dict(credentials["admin_tokens"])
    if iap_audience is not None:
        record["iap_audience"] = iap_audience
    return record, credentials


def validate_tenants(records: list) -> None:
    """Run the gateway's own startup checks on the candidate tenants file."""
    from planner_web import TenantPlannerWeb

    with tempfile.TemporaryDirectory() as scratch:
        scratch_dir = Path(scratch)
        (scratch_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        config = scratch_dir / "tenants.json"
        config.write_text(json.dumps(records), encoding="utf-8")
        gateway = TenantPlannerWeb(config_path=config, static_dir=scratch_dir)

        async def start():
            async with gateway.lifespan(None):
                pass

        try:
            asyncio.run(start())
        except RuntimeError as error:
            raise ProvisionError(f"The gateway would reject this configuration: {error}") from error


def _write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)


def _keep_access(staged: Path, live: Path) -> str | None:
    """Give the replacement the live file's owner, group and mode, with nothing for other users.

    Returns what the operator still has to check. Windows has no owner or mode to copy.
    """
    if not hasattr(os, "chown"):
        return None
    current = live.stat()
    wanted = current.st_mode & 0o770
    mode = wanted
    notes = []
    try:
        os.chown(staged, current.st_uid, current.st_gid)
    except OSError:
        try:
            os.chown(staged, -1, current.st_gid)
        except OSError:
            mode &= 0o700  # The group bits would now open the file to a different group.
        notes.append(f"{live} could not keep its ownership. Before restarting the gateway, restore owner "
                     f"{current.st_uid}, group {current.st_gid} and mode {wanted:o}.")
    os.chmod(staged, mode)
    if current.st_mode & 0o007:
        notes.append(f"Access for other users was removed from {live}. Before restarting the gateway, check "
                     "that its account owns the file or is in the file's group.")
    return " ".join(notes) or None


def provision(tenants_file: Path, out_dir: Path, origin: str, user_specs: list[str], database_url: str, *,
              port: int | None = None, iap_audience: str | None = None) -> dict:
    tenants_file = _outside_repository(tenants_file, "tenants file")
    out_dir = _outside_repository(out_dir, "output directory")
    if not database_url.strip():
        raise ProvisionError("Give the workspace its own database URL")
    records = json.loads(tenants_file.read_text(encoding="utf-8")) if tenants_file.exists() else []
    if not isinstance(records, list):
        raise ProvisionError("The tenants file must contain a JSON list")
    if len(records) >= 64:
        raise ProvisionError("The gateway supports at most 64 workspaces")
    users = _parse_users(user_specs, iap_audience is not None)
    record, credentials = build_workspace(records, origin, users, port=port, iap_audience=iap_audience)
    candidate = [*records, record]
    validate_tenants(candidate)

    host = urlsplit(origin).hostname
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {kind: out_dir / f"{host}.{kind}" for kind in ("env", "admins.json", "credentials.json")}
    existing = [str(path) for path in paths.values() if path.exists()]
    if existing:
        raise ProvisionError(f"Refusing to overwrite {', '.join(existing)}")
    admins = {name: sha256(token.encode()).hexdigest() for name, token in credentials["admin_tokens"].items()}
    env_lines = [
        "APP_ENV=production",
        f"DATABASE_URL={database_url.strip()}",
        f"INDOFLOW_API_TOKEN={record['api_token']}",
        f"INDOFLOW_REVIEWER_TOKEN={record['reviewer_api_token']}",
        f"CORS_ORIGINS={origin}",
    ]
    if admins:
        env_lines.append(f"INDOFLOW_ADMIN_USERS_FILE={paths['admins.json']}")
    else:
        env_lines.append(f"INDOFLOW_ADMIN_TOKEN={secrets.token_hex(32)}")
    _write_private(paths["env"], "\n".join(env_lines) + "\n")
    if admins:
        _write_private(paths["admins.json"], json.dumps(admins, indent=2) + "\n")
    _write_private(paths["credentials.json"], json.dumps(credentials, indent=2) + "\n")

    staged = tenants_file.with_name(tenants_file.name + ".new")
    staged.unlink(missing_ok=True)  # From an interrupted run; _write_private never reuses a file.
    _write_private(staged, json.dumps(candidate, indent=2) + "\n")
    warning = _keep_access(staged, tenants_file) if tenants_file.exists() else None
    os.replace(staged, tenants_file)
    return {
        "origin": origin,
        "api_port": record["api_port"],
        "env_file": str(paths["env"]),
        "admins_file": str(paths["admins.json"]) if admins else None,
        "credentials_file": str(paths["credentials.json"]),
        "warning": warning,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tenants-file", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True, help="Where the env and credential files go")
    parser.add_argument("--origin", required=True, help="Public HTTPS origin, for example https://south.factory.example")
    parser.add_argument("--database-url", required=True, help="The workspace's own database")
    parser.add_argument("--user", action="append", default=[], help="name:role, or name:role:subject with --iap-audience")
    parser.add_argument("--port", type=int, help="Private API port; defaults to the next free port from 8101")
    parser.add_argument("--iap-audience", help="Use Google IAP sign-in with this signed-header audience")
    args = parser.parse_args(argv)
    try:
        summary = provision(
            args.tenants_file, args.out_dir, args.origin, args.user, args.database_url,
            port=args.port, iap_audience=args.iap_audience,
        )
    except (ProvisionError, OSError, json.JSONDecodeError) as error:
        print(f"Workspace not provisioned. {error}", file=sys.stderr)
        return 1
    print(f"Provisioned {summary['origin']} on private port {summary['api_port']}.")
    print(f"Start its API with the settings in {summary['env_file']}, bound to 127.0.0.1:{summary['api_port']}.")
    print(f"Hand over the one-time credentials in {summary['credentials_file']} through a secure channel, "
          "then delete that file.")
    if summary["warning"]:
        print(f"Warning: {summary['warning']}", file=sys.stderr)
    print("Restart the planner gateway to load the new workspace.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
