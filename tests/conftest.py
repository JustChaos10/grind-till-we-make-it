from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

_test_directory = Path(tempfile.mkdtemp(prefix="indoflow-tests-"))
_project_root = str(Path(__file__).resolve().parents[1])
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)
os.environ["APP_ENV"] = "development"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(_test_directory / 'api.db').as_posix()}"
os.environ.pop("INDOFLOW_API_TOKEN", None)
os.environ.pop("INDOFLOW_ADMIN_TOKEN", None)
os.environ.pop("INDOFLOW_REVIEWER_TOKEN", None)
os.environ.pop("INDOFLOW_ADMIN_USERS_FILE", None)
os.environ.pop("INDOFLOW_QUALITY_RELEASE_CODES", None)
os.environ.pop("INDOFLOW_RETENTION_DAYS", None)
os.environ.pop("INDOFLOW_RETENTION_INTERVAL_HOURS", None)
os.environ.pop("INDOFLOW_SCHEDULE_EXPIRATION_DAYS", None)
os.environ.pop("INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS", None)
os.environ.pop("INDOFLOW_ERP_FEED_URL", None)
os.environ.pop("INDOFLOW_ERP_FEED_TOKEN", None)
os.environ.pop("INDOFLOW_ERP_SYNC_INTERVAL_MINUTES", None)
os.environ.pop("INDOFLOW_EARLY_PLANNING", None)
for prefix in ("INDOFLOW_MACHINE_ACTIVITY", "INDOFLOW_QUEUE_VISITS", "INDOFLOW_DISPATCH"):
    os.environ.pop(f"{prefix}_TOKEN", None)
    os.environ.pop(f"{prefix}_SOURCE", None)

from database import engine  # noqa: E402
from kept_plans import kept_plans  # noqa: E402
from main import app  # noqa: E402
import solver  # noqa: E402
from solve_controls import search_turns  # noqa: E402
app.state.database_path = str(_test_directory / "api.db")


@pytest.fixture(autouse=True)
def forget_kept_plans():
    """Many tests plan the same seeded factory; none may be answered with a plan from another test."""
    search_turns.stop_early()
    kept_plans.clear()


# These judge plan quality, or check a saved plan against a second process that uses the normal budget.
FULL_SEARCH_MODULES = {
    "test_furnace_grouping", "test_indoflow", "test_realworld_chaos", "test_runtime_archive", "test_solver",
}


@pytest.fixture(autouse=True)
def quick_dispatch(request):
    """Dispatch rules spend most of their time trying to combine furnace runs. Elsewhere a few tries do."""
    # Not the monkeypatch fixture: asking for it here would undo every test's patches after its own clean-up.
    with pytest.MonkeyPatch.context() as patch:
        if request.module.__name__.rsplit(".", 1)[-1] not in FULL_SEARCH_MODULES:
            patch.setattr(solver, "FURNACE_SHARING_ORDER_BUDGET", 600)
        yield


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(engine.dispose())
    shutil.rmtree(_test_directory, ignore_errors=True)
