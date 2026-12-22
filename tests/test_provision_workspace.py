"""Operator workspace provisioning writes a configuration the gateway and API accept."""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

import admin_accounts
import provision_workspace
from planner_web import verify_password


def _env(path: Path) -> dict:
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


def test_provisioning_adds_validated_workspaces_with_working_credentials(tmp_path):
    tenants = tmp_path / "tenants.json"
    out = tmp_path / "secrets"
    north = provision_workspace.provision(
        tenants, out, "https://north.factory.test", ["alex:admin", "sam:planner", "rita:reviewer"],
        "postgresql+asyncpg://north@db.invalid/north",
    )
    south = provision_workspace.provision(
        tenants, out, "https://south.factory.test", ["sam:planner"], "postgresql+asyncpg://south@db.invalid/south",
    )
    records = json.loads(tenants.read_text(encoding="utf-8"))
    assert [record["api_port"] for record in records] == [8101, 8102] == [north["api_port"], south["api_port"]]
    provision_workspace.validate_tenants(records)

    credentials = json.loads(Path(north["credentials_file"]).read_text(encoding="utf-8"))
    record = records[0]
    for name, password in credentials["passwords"].items():
        assert verify_password(password, record["users"][name]["password_hash"])
    assert {name: user["role"] for name, user in record["users"].items()} == {
        "alex": "admin", "sam": "planner", "rita": "reviewer",
    }
    assert record["admin_tokens"] == credentials["admin_tokens"]

    env = _env(Path(north["env_file"]))
    assert env["APP_ENV"] == "production"
    assert env["INDOFLOW_API_TOKEN"] == record["api_token"]
    assert env["INDOFLOW_REVIEWER_TOKEN"] == record["reviewer_api_token"]
    assert len(env["INDOFLOW_API_TOKEN"]) >= 32 and len(env["INDOFLOW_REVIEWER_TOKEN"]) >= 32
    accounts = admin_accounts._read_accounts(env["INDOFLOW_ADMIN_USERS_FILE"], env["INDOFLOW_API_TOKEN"], "")
    assert dict(accounts) == {"alex": sha256(credentials["admin_tokens"]["alex"].encode()).hexdigest()}

    # A workspace without administrators still gets the separate admin token production requires.
    south_env = _env(Path(south["env_file"]))
    assert len(south_env["INDOFLOW_ADMIN_TOKEN"]) == 64 and south["admins_file"] is None
    for secret in (record["api_token"], *credentials["passwords"].values()):
        assert secret not in tenants.read_text(encoding="utf-8").replace(record["api_token"], "") or secret == record["api_token"]


def test_managed_sign_in_workspace_records_subjects_not_passwords(tmp_path):
    summary = provision_workspace.provision(
        tmp_path / "tenants.json", tmp_path / "out", "https://east.factory.test",
        ["alex:planner:accounts.google.com:1234"], "sqlite+aiosqlite:///east.db", iap_audience="/projects/1/east",
    )
    record = json.loads((tmp_path / "tenants.json").read_text(encoding="utf-8"))[0]
    assert record["users"] == {"alex": {"subject": "accounts.google.com:1234", "role": "planner"}}
    assert record["iap_audience"] == "/projects/1/east"
    assert json.loads(Path(summary["credentials_file"]).read_text(encoding="utf-8"))["passwords"] == {}


@pytest.mark.parametrize("origin, users, message", [
    ("http://north.factory.test", ["sam:planner"], "origin must look like"),
    ("https://North.factory.test", ["sam:planner"], "origin must look like"),
    ("https://north.factory.test", ["sam:owner"], "role planner, reviewer or admin"),
    ("https://north.factory.test", ["sam:planner", "sam:admin"], "distinct name"),
    ("https://north.factory.test", [], "at least one user"),
])
def test_invalid_requests_write_nothing(tmp_path, origin, users, message):
    with pytest.raises(provision_workspace.ProvisionError, match=message):
        provision_workspace.provision(tmp_path / "tenants.json", tmp_path / "out", origin, users, "sqlite:///x.db")
    assert not (tmp_path / "tenants.json").exists() and not (tmp_path / "out").exists()


def test_duplicates_repository_paths_and_existing_files_are_refused(tmp_path):
    tenants, out = tmp_path / "tenants.json", tmp_path / "out"
    provision_workspace.provision(tenants, out, "https://north.factory.test", ["sam:planner"], "sqlite:///n.db")
    before = tenants.read_text(encoding="utf-8")
    with pytest.raises(provision_workspace.ProvisionError, match="already exists"):
        provision_workspace.provision(tenants, out, "https://north.factory.test", ["sam:planner"], "sqlite:///n.db")
    with pytest.raises(provision_workspace.ProvisionError, match="already assigned"):
        provision_workspace.provision(tenants, out, "https://south.factory.test", ["sam:planner"], "sqlite:///s.db",
                                      port=8101)
    with pytest.raises(provision_workspace.ProvisionError, match="outside the repository"):
        provision_workspace.provision(provision_workspace.REPOSITORY / "tenants.json", out,
                                      "https://south.factory.test", ["sam:planner"], "sqlite:///s.db")
    (out / "south.factory.test.env").write_text("keep", encoding="utf-8")
    with pytest.raises(provision_workspace.ProvisionError, match="Refusing to overwrite"):
        provision_workspace.provision(tenants, out, "https://south.factory.test", ["sam:planner"], "sqlite:///s.db")
    assert tenants.read_text(encoding="utf-8") == before
    assert (out / "south.factory.test.env").read_text(encoding="utf-8") == "keep"


def test_command_line_reports_without_printing_secrets(tmp_path, capsys):
    code = provision_workspace.main([
        "--tenants-file", str(tmp_path / "tenants.json"), "--out-dir", str(tmp_path / "out"),
        "--origin", "https://north.factory.test", "--database-url", "sqlite:///n.db", "--user", "sam:planner",
    ])
    output = capsys.readouterr()
    record = json.loads((tmp_path / "tenants.json").read_text(encoding="utf-8"))[0]
    assert code == 0 and "Provisioned https://north.factory.test on private port 8101" in output.out
    assert record["api_token"] not in output.out + output.err
    assert provision_workspace.main(["--tenants-file", str(tmp_path / "tenants.json"), "--out-dir",
                                     str(tmp_path / "out"), "--origin", "https://north.factory.test",
                                     "--database-url", "sqlite:///n.db", "--user", "sam:planner"]) == 1
    assert "already exists" in capsys.readouterr().err


def test_tenants_file_is_replaced_by_a_private_file(tmp_path, monkeypatch):
    tenants = tmp_path / "tenants.json"
    # Left behind by an interrupted run, readable by everyone.
    stale = tmp_path / "tenants.json.new"
    stale.write_text("stale", encoding="utf-8")
    stale.chmod(0o644)
    created = {}
    real_open = os.open

    def recording_open(path, flags, mode=0o777, **kwargs):
        if flags & os.O_EXCL:
            created[Path(path).name] = mode
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(provision_workspace.os, "open", recording_open)
    provision_workspace.provision(
        tenants, tmp_path / "secrets", "https://north.factory.test", ["sam:planner"],
        "postgresql+asyncpg://north@db.invalid/north",
    )
    assert created["tenants.json.new"] == 0o600 and not stale.exists()
    if os.name == "posix":
        assert tenants.stat().st_mode & 0o777 == 0o600
