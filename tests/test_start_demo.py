"""The one-command demo must stay on its own temporary data and leave other programs alone."""
import importlib.util
import os
from pathlib import Path
import socket

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "start_demo.py"
spec = importlib.util.spec_from_file_location("start_demo", SCRIPT)
start_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(start_demo)


def test_demo_settings_ignore_the_presenters_own_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://plant.example/real")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "x" * 32)
    monkeypatch.setenv("INDOFLOW_MAX_SOLVER_SECONDS", "60")
    monkeypatch.setenv("APP_ENV", "production")
    env = start_demo.demo_environment(tmp_path / "demo.db", "http://127.0.0.1:8000")
    assert env["DATABASE_URL"] == f"sqlite+aiosqlite:///{(tmp_path / 'demo.db').as_posix()}"
    assert env["APP_ENV"] == "development"
    assert env["INDOFLOW_DETERMINISTIC_SEARCH"] == "true"
    assert env["INDOFLOW_SOLVE_DEADLINE_SECONDS"] == "120"
    assert {name for name in env if name.upper().startswith("INDOFLOW_")} == {
        "INDOFLOW_API_URL", "INDOFLOW_DETERMINISTIC_SEARCH", "INDOFLOW_SOLVE_DEADLINE_SECONDS"}
    assert os.environ["APP_ENV"] == "production"  # Only the child processes get the demo settings.


def test_a_busy_port_stops_the_demo_before_anything_starts(monkeypatch):
    monkeypatch.setattr(start_demo.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("started a process"))
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        monkeypatch.setattr("sys.argv", ["start_demo.py", "--api-port", str(port), "--web-port", "1"])
        with pytest.raises(SystemExit, match=f"Port {port} is already in use"):
            start_demo.main()
