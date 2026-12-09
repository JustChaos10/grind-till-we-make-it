"""Keep the exact backend code of every runtime that saved a verifiable scenario.

A verified replay must run the code that produced the saved result. Each runtime
fingerprint is stored once with the source of every top-level backend module, the
Python and OR-Tools versions, and a SHA-256 per file. File contents are stored once
however many runtimes share them. Replay bundles carry the archive, and
``verify_replay_bundle.py --use-archived-runtime`` runs that archived code.
"""

from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import platform

import ortools
from sqlalchemy import select

from models import RuntimeArchive, RuntimeSourceFile
from replay_verification import solver_runtime

ROOT = Path(__file__).resolve().parent
ARCHIVE_VERSION = 1


@lru_cache(maxsize=1)
def runtime_sources() -> dict[str, str]:
    """Every top-level backend module, so archived code never imports newer code."""
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(ROOT.glob("*.py"))}


def environment() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "ortools": ortools.__version__,
        "system": platform.system(),
        "machine": platform.machine(),
    }


def file_digest(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


async def archive_current_runtime(session) -> str:
    """Store the running code under its runtime fingerprint, once. Returns the fingerprint."""
    runtime = solver_runtime()
    if await session.get(RuntimeArchive, runtime) is not None:
        return runtime
    sources = runtime_sources()
    manifest = {name: file_digest(content) for name, content in sources.items()}
    known = set((await session.scalars(select(RuntimeSourceFile.sha256).where(
        RuntimeSourceFile.sha256.in_(list(manifest.values())),
    ))).all())
    for name, content in sources.items():
        digest = manifest[name]
        if digest not in known:
            session.add(RuntimeSourceFile(sha256=digest, content=content))
            known.add(digest)
    session.add(RuntimeArchive(
        runtime=runtime, archive_version=ARCHIVE_VERSION, created_at=datetime.now(timezone.utc),
        files=manifest, **environment(),
    ))
    await session.flush()
    return runtime


async def load_runtime_archive(session, runtime: str) -> dict | None:
    """The archived code for a runtime fingerprint, as carried in a replay bundle."""
    archive = await session.get(RuntimeArchive, runtime)
    if archive is None:
        return None
    contents = {row.sha256: row.content for row in (await session.scalars(select(RuntimeSourceFile).where(
        RuntimeSourceFile.sha256.in_(list(archive.files.values())),
    ))).all()}
    return {
        "archive_version": archive.archive_version,
        "runtime": archive.runtime,
        "python": archive.python,
        "ortools": archive.ortools,
        "system": archive.system,
        "machine": archive.machine,
        "files": {name: {"sha256": digest, "content": contents[digest]} for name, digest in archive.files.items()},
    }


def check_runtime_archive(archive: dict, runtime: str) -> dict[str, str]:
    """Return the archived files after checking their integrity; raise ValueError otherwise."""
    if not isinstance(archive, dict) or archive.get("archive_version") != ARCHIVE_VERSION:
        raise ValueError("Unsupported runtime archive version")
    if archive.get("runtime") != runtime:
        raise ValueError("The runtime archive belongs to a different scheduling runtime")
    files = archive.get("files")
    if not isinstance(files, dict) or "verify_replay_bundle.py" not in files or "solver.py" not in files:
        raise ValueError("The runtime archive is incomplete")
    sources = {}
    for name, entry in files.items():
        if (not isinstance(name, str) or not name.endswith(".py") or "/" in name or "\\" in name
                or name.startswith(".") or not isinstance(entry, dict)):
            raise ValueError("The runtime archive contains an invalid file name")
        content = entry.get("content")
        if not isinstance(content, str) or file_digest(content) != entry.get("sha256"):
            raise ValueError(f"Archived file {name} failed its integrity check")
        sources[name] = content
    return sources
