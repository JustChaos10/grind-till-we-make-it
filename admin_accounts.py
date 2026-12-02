"""Load named administrators and authenticate high-entropy API credentials."""

from functools import lru_cache
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import Path
import re


ACCOUNT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
HEX_TOKEN = re.compile(r"[0-9a-f]{64}")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate administrator ID")
    return result


@lru_cache(maxsize=1)
def _read_accounts(path: str, planner_token: str, shared_token: str) -> tuple[tuple[str, str], ...]:
    if not path:
        return ()
    try:
        accounts = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(accounts, dict) or not accounts:
            raise ValueError
        fingerprints = {sha256(token.encode()).hexdigest() for token in (planner_token, shared_token) if token}
        for account, fingerprint in accounts.items():
            if (not ACCOUNT_ID.fullmatch(account) or not isinstance(fingerprint, str)
                    or not HEX_TOKEN.fullmatch(fingerprint) or fingerprint in fingerprints):
                raise ValueError
            fingerprints.add(fingerprint)
    except (OSError, ValueError, RecursionError):
        raise RuntimeError("Invalid INDOFLOW_ADMIN_USERS_FILE administrator credentials") from None
    return tuple(accounts.items())


def configured_accounts() -> tuple[tuple[str, str], ...]:
    return _read_accounts(
        os.getenv("INDOFLOW_ADMIN_USERS_FILE", ""),
        os.getenv("INDOFLOW_API_TOKEN", ""),
        os.getenv("INDOFLOW_ADMIN_TOKEN", ""),
    )


def named_actor(token: str, accounts: tuple[tuple[str, str], ...]) -> str | None:
    if not HEX_TOKEN.fullmatch(token):
        return None
    candidate = sha256(token.encode()).hexdigest()
    actor = None
    for account, fingerprint in accounts:
        if compare_digest(candidate, fingerprint):
            actor = account
    return actor
