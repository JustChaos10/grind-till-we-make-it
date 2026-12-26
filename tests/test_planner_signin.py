"""A page sends several requests at once. When the 60 second memory of a checked password has lapsed, they
share one password check. Wrong passwords must be limited exactly as when every request ran its own."""
import asyncio
import threading

import httpx
import pytest
from starlette.responses import JSONResponse

import planner_web
from planner_web import PlannerWeb, password_hash

ORIGIN = "https://planner.test"
RIGHT = ("test-planner", "test-secret")
WRONG = ("test-planner", "wrong")
HASHES = {"test-planner": password_hash("test-secret"), "second": password_hash("second-secret")}


@pytest.fixture
def app(tmp_path):
    (tmp_path / "index.html").write_text("<html>Planner build</html>")

    async def backend(scope, receive, send):
        await JSONResponse({"ok": True})(scope, receive, send)

    return PlannerWeb(origin=ORIGIN, users=dict(HASHES), token="server-only-test-token",
                      static_dir=tmp_path, backend=backend)


class Checks:
    """Counts password checks, and holds them until every request of a burst has arrived."""

    def __init__(self, monkeypatch):
        self.passwords = []
        self.gate = threading.Event()
        self.gate.set()
        real = planner_web.verify_password

        def held(password, encoded):
            self.passwords.append(password)
            assert self.gate.wait(10)
            return real(password, encoded)

        monkeypatch.setattr(planner_web, "verify_password", held)


@pytest.fixture
def checks(monkeypatch):
    return Checks(monkeypatch)


def burst(app, checks, credentials, while_checking=None):
    """Send one request per credential at the same time and return their status codes in order."""

    async def run():
        checks.gate.clear()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as browser:
            requests = [asyncio.create_task(browser.get("/api/catalog", auth=item)) for item in credentials]
            await asyncio.sleep(0.2)
            if while_checking:
                while_checking()
            checks.gate.set()
            return [(await request).status_code for request in requests]

    return asyncio.run(run())


def failures(app, bucket="test-planner"):
    started, failed, checking = app.login_attempts[bucket]
    assert checking == 0 and app.verifications_inflight == 0
    return failed


def test_parallel_requests_with_the_right_password_are_all_served_from_one_check(app, checks):
    assert burst(app, checks, [RIGHT] * 6) == [200] * 6
    assert checks.passwords == ["test-secret"]
    assert failures(app) == 0
    assert burst(app, checks, [RIGHT] * 6) == [200] * 6
    assert len(checks.passwords) == 1


def test_the_right_password_is_served_in_parallel_after_earlier_mistakes(app, checks):
    for _ in range(4):
        assert burst(app, checks, [WRONG]) == [401]
    assert burst(app, checks, [RIGHT] * 4) == [200] * 4
    assert failures(app) == 4


def test_parallel_wrong_passwords_are_refused_and_counted_as_before(app, checks):
    """The same guess many times at once: two are answered and counted, the rest told to slow down."""
    assert burst(app, checks, [WRONG] * 6) == [401, 401, 429, 429, 429, 429]
    assert failures(app) == 2
    assert burst(app, checks, [WRONG] * 6) == [401, 401, 429, 429, 429, 429]
    assert failures(app) == 4
    assert burst(app, checks, [WRONG] * 6) == [401, 429, 429, 429, 429, 429]
    assert failures(app) == 5
    checked = len(checks.passwords)
    assert burst(app, checks, [WRONG] * 6) == [429] * 6
    assert burst(app, checks, [RIGHT] * 6) == [429] * 6
    assert len(checks.passwords) == checked


def test_parallel_different_guesses_get_no_more_checks_than_before(app, checks):
    guesses = [("test-planner", f"guess-{number}") for number in range(12)]
    assert sorted(burst(app, checks, guesses)) == [401, 401] + [429] * 10
    assert len(checks.passwords) == 2
    for number in range(12):
        burst(app, checks, [("test-planner", f"later-{number}-{copy}") for copy in range(3)])
    assert len(checks.passwords) == 5
    assert failures(app) == 5


def test_the_limit_across_accounts_stays_at_eight_checks_at_once(app, checks):
    app.configure()
    for number in range(5):
        app.users[f"user-{number}"] = HASHES["second"]
        app.roles[f"user-{number}"] = "planner"
    # Two places per account or unknown-name bucket, so these fill the eight places shared by everyone.
    wrong = [(name, f"wrong-{copy}") for name in ("test-planner", "second", "user-0", "user-1") for copy in range(2)]
    statuses = burst(app, checks, [*wrong, ("user-2", "second-secret"), ("user-2", "second-secret")])
    assert statuses == [401] * 8 + [429, 429]
    assert len(checks.passwords) == 8


def test_a_wrong_password_never_shares_the_check_of_the_right_one(app, checks):
    assert burst(app, checks, [RIGHT, WRONG, RIGHT, WRONG, RIGHT]) == [200, 401, 200, 429, 200]
    assert sorted(checks.passwords) == ["test-secret", "wrong"]
    assert failures(app) == 1


def test_unknown_names_answer_parallel_requests_like_known_ones(app, checks):
    """Otherwise the number or timing of checks would show which account names exist."""
    assert burst(app, checks, [("nobody", "wrong")] * 6) == [401, 401, 429, 429, 429, 429]
    assert failures(app, None) == 2
    known = len(checks.passwords)
    assert burst(app, checks, [WRONG] * 6) == [401, 401, 429, 429, 429, 429]
    assert len(checks.passwords) - known == known == 1


@pytest.mark.parametrize("change", [
    lambda users: users.pop("test-planner"),
    lambda users: users.__setitem__("test-planner", HASHES["second"]),
], ids=["removed", "new password"])
def test_an_account_changed_during_the_check_is_refused_to_everyone_waiting(app, checks, change):
    app.configure()
    statuses = burst(app, checks, [RIGHT] * 5, while_checking=lambda: change(app.users))
    assert set(statuses) <= {401, 429} and 401 in statuses
    assert not app.verified_credentials


def test_only_so_many_requests_wait_for_one_check(app, checks):
    statuses = burst(app, checks, [RIGHT] * 30)
    # Two take the places the limits allow and MAX_WAITING more wait without one.
    served = 2 + planner_web.MAX_WAITING_SIGN_INS
    assert statuses == [200] * served + [429] * (30 - served)
    assert len(checks.passwords) == 1
    assert failures(app) == 0


def test_the_same_password_for_another_account_does_not_share_a_check(app, checks):
    app.configure()
    app.users["second"] = app.users["test-planner"]
    app.roles["second"] = "planner"
    assert burst(app, checks, [RIGHT, ("second", RIGHT[1]), ("nobody", RIGHT[1])]) == [200, 200, 401]
    assert len(checks.passwords) == 3


def settle(app, checks, disturb):
    """Hold one check, send four requests with the right password, disturb them, and collect what each got."""

    async def run():
        checks.gate.clear()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as browser:
            requests = [asyncio.create_task(browser.get("/api/catalog", auth=RIGHT)) for _ in range(4)]
            await asyncio.sleep(0.2)
            disturb(requests)
            checks.gate.set()
            done = asyncio.gather(*requests, return_exceptions=True)
            results = await asyncio.wait_for(done, 10)  # nobody may be left waiting
        return [getattr(result, "status_code", type(result)) for result in results]

    return asyncio.run(run())


def nothing_left(app):
    assert not app.password_checks
    assert app.verifications_inflight == 0
    assert all(attempt[2] == 0 for attempt in app.login_attempts.values())


def test_a_crashed_check_releases_and_refuses_everyone_waiting(app, checks, monkeypatch):
    real = planner_web.verify_password

    def crash(password, encoded):
        real(password, encoded)
        raise RuntimeError("check failed")

    monkeypatch.setattr(planner_web, "verify_password", crash)
    # The request that ran the check fails; the one with a place is refused, the two without are told to retry.
    assert settle(app, checks, lambda requests: None) == [RuntimeError, 401, 429, 429]
    nothing_left(app)
    assert not app.verified_credentials
    monkeypatch.setattr(planner_web, "verify_password", real)
    assert burst(app, checks, [RIGHT]) == [200]


def test_a_cancelled_check_releases_and_refuses_everyone_waiting(app, checks):
    statuses = settle(app, checks, lambda requests: requests[0].cancel())
    assert statuses[0] is asyncio.CancelledError
    assert set(statuses[1:]) <= {200, 401, 429}
    nothing_left(app)


@pytest.mark.parametrize("number", [1, 3], ids=["with a place", "without one"])
def test_a_cancelled_waiter_does_not_disturb_the_others(app, checks, number):
    statuses = settle(app, checks, lambda requests: requests[number].cancel())
    assert statuses[number] is asyncio.CancelledError
    assert [status for index, status in enumerate(statuses) if index != number] == [200] * 3
    nothing_left(app)


def test_no_plain_password_is_kept_or_logged(app, checks, caplog):
    secrets = ("test-secret", "wrong", "dGVzdC1wbGFubmVyOnRlc3Qtc2VjcmV0")  # the last is the Basic header
    held = []
    caplog.set_level("DEBUG")
    caplog.clear()
    for credential in (RIGHT, WRONG):
        burst(app, checks, [credential] * 3, while_checking=lambda: held.append(repr(vars(app))))
    held.append(repr(vars(app)))
    logged = "".join(record.getMessage() for record in caplog.records)
    assert "PasswordCheck(" in held[0]
    for secret in secrets:
        assert secret not in logged and all(secret not in state for state in held), secret
