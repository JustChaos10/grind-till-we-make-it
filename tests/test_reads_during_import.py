"""Page loads must not wait behind an import that is itself waiting for a plan.

PostgreSQL queues a new shared lock behind a waiting writer, so pages that only read use a snapshot
instead. The suite runs on SQLite, so these tests stand in for a PostgreSQL session and check the
first statement each request sends: that statement decides whether the request can be held up.
"""
from types import SimpleNamespace

import pytest

from database import get_session
from main import app

SNAPSHOT = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
SHARED_LOCK = "SELECT pg_advisory_xact_lock_shared(449010103322)"


class FirstStatement(Exception):
    pass


class PostgresSession:
    """Records the first thing a request asks of the database, then stops the request."""

    def __init__(self, sent):
        self.sent = sent

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    async def execute(self, statement, *args, **kwargs):
        self.sent.append(str(statement))
        raise FirstStatement

    scalars = scalar = get = execute

    async def rollback(self):
        pass


def first_statements(client, method, path, body=None):
    sent = []
    app.dependency_overrides[get_session] = lambda: PostgresSession(sent)
    try:
        with pytest.raises(FirstStatement):
            client.request(method, path, json=body)
    finally:
        app.dependency_overrides.pop(get_session)
    return sent


@pytest.mark.parametrize("path", [
    "/api/factory/metadata",
    "/api/factory/readiness",
    "/api/flow-board",
    "/api/catalog",
    "/api/exceptions",
    "/api/stage-queue-history?work_order_id=WO-1",
    "/api/resource-utilization?resource_id=F-1",
])
def test_a_page_that_only_reads_takes_a_snapshot_and_no_lock(client, path):
    assert first_statements(client, "GET", path) == [SNAPSHOT]


@pytest.mark.parametrize("path, body", [
    ("/api/schedule/optimize", {}),
    ("/api/schedule/simulate", {}),
    ("/api/schedule/objectives", {}),
    ("/api/schedule/promise", {"sku_code": "SKU", "quantity": 1, "requested_due_hours": 1, "priority": 3}),
    ("/api/schedule/replay", {"schedule_id": "sv-1"}),
])
def test_a_planning_request_still_holds_the_factory_lock(client, path, body):
    """A plan must keep imports out until it is saved, so it cannot move to a snapshot."""
    assert first_statements(client, "POST", path, body) == [SHARED_LOCK]
