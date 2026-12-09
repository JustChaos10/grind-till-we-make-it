"""Verify a trusted IndoFlow replay bundle in its archived scheduling runtime."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from fastapi import HTTPException


BUNDLE_VERSION = 1
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
FINGERPRINT = re.compile(r"sha256:[a-f0-9]{64}")


def check_bundle(bundle: dict, supported_snapshot_version: int) -> None:
    from provenance import snapshot_fingerprint
    from replay_verification import REPLAY_VERIFICATION_VERSION

    if not isinstance(bundle, dict) or bundle.get("bundle_version") != BUNDLE_VERSION:
        raise ValueError("Unsupported replay bundle version")
    if bundle.get("snapshot_version") != supported_snapshot_version:
        raise ValueError("Unsupported factory snapshot version")
    provenance = bundle.get("verification")
    if (not isinstance(provenance, dict) or provenance.get("version") not in (1, REPLAY_VERIFICATION_VERSION)
            or any(not FINGERPRINT.fullmatch(str(provenance.get(key)))
                   for key in ("runtime", "reference", "scenario"))):
        raise ValueError("The scenario has no valid runtime and result fingerprints")
    if provenance["version"] == REPLAY_VERIFICATION_VERSION and provenance.get("reproducible") is not True:
        raise ValueError("The scenario's search stopped on the wall-clock safety limit and cannot be reproduced")
    if not isinstance(bundle.get("scenario_inputs"), dict) or not isinstance(bundle.get("captured_at"), str):
        raise ValueError("The scenario has incomplete saved inputs")
    snapshot = bundle.get("factory_snapshot")
    try:
        if (not isinstance(snapshot, dict) or set(snapshot) != {"resources", "parts", "orders"}
                or snapshot_fingerprint(snapshot) != bundle.get("snapshot_id")):
            raise ValueError("Snapshot fingerprint mismatch")
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("The factory snapshot failed its integrity check") from error


async def verify_bundle(bundle: dict) -> None:
    from main import PlanningGrid, ScenarioRequest, _simulate_run
    from models import Part, Resource, WorkOrder
    from provenance import REPLAY_SNAPSHOT_VERSION
    from replay_verification import solver_runtime

    check_bundle(bundle, REPLAY_SNAPSHOT_VERSION)
    expected = bundle["verification"]
    if solver_runtime() != expected["runtime"]:
        raise ValueError(f"Load the original scheduling runtime {expected['runtime']}")
    snapshot = bundle["factory_snapshot"]
    try:
        factory = (
            [Resource(**row) for row in snapshot["resources"]],
            [Part(**row) for row in snapshot["parts"]],
            [WorkOrder(**row) for row in snapshot["orders"]],
        )
        inputs = ScenarioRequest.model_validate({
            **bundle["scenario_inputs"],
            "objective_profile": bundle["objective_profile"],
            "time_limit_seconds": bundle["time_limit_seconds"],
            "save_name": None,
        })
        grid = PlanningGrid(bundle["planning_step_minutes"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("The scenario uses incompatible saved inputs") from error
    result = await _simulate_run(
        inputs, None, factory=factory, captured_at=bundle["captured_at"], grid=grid, expected_replay=expected,
    )
    if result["provenance"]["input_snapshot_id"] != bundle["snapshot_id"]:
        raise ValueError("The verifier loaded different factory inputs")


def run_archived_runtime(bundle_path: Path, bundle: dict) -> int:
    """Verify the bundle with the code archived in it, run from a temporary folder."""
    from runtime_archive import check_runtime_archive, environment

    archive = bundle.get("runtime_archive") if isinstance(bundle, dict) else None
    if archive is None:
        raise ValueError("This bundle carries no archived runtime; export it again from a current IndoFlow")
    runtime = (bundle.get("verification") or {}).get("runtime")
    files = check_runtime_archive(archive, runtime)
    current = environment()
    mismatched = [
        f"{key} {archive.get(key)} (this machine has {current[key]})"
        for key in ("python", "ortools", "system", "machine") if archive.get(key) != current[key]
    ]
    if mismatched:
        # A different interpreter or solver can change results, so never run it here.
        raise ValueError("Run the archived runtime with " + ", ".join(mismatched))
    with tempfile.TemporaryDirectory() as folder:
        for name, content in files.items():
            (Path(folder) / name).write_text(content, encoding="utf-8")
        env = {
            **os.environ, "APP_ENV": "development",
            "DATABASE_URL": f"sqlite+aiosqlite:///{(Path(folder) / 'unused.db').as_posix()}",
        }
        result = subprocess.run(
            # -E and -s ignore PYTHON* variables and user packages; the archived folder comes first on the path.
            [sys.executable, "-E", "-s", str(Path(folder) / "verify_replay_bundle.py"), str(bundle_path.resolve())],
            cwd=folder, env=env, capture_output=True, text=True,
        )
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument(
        "--use-archived-runtime", action="store_true",
        help="Verify with the scheduling code archived in the bundle instead of this checkout. "
             "This runs Python code carried in the bundle: use only bundles exported from your own IndoFlow.",
    )
    args = parser.parse_args()
    try:
        with args.bundle.open("rb") as source:
            raw = source.read(MAX_BUNDLE_BYTES + 1)
        if len(raw) > MAX_BUNDLE_BYTES:
            raise ValueError("Replay bundle exceeds 64 MiB")
        bundle = json.loads(raw)
        if args.use_archived_runtime:
            raise SystemExit(run_archived_runtime(args.bundle, bundle))
        asyncio.run(verify_bundle(bundle))
    except (OSError, ValueError, HTTPException) as error:
        parser.exit(1, f"Replay verification failed. {getattr(error, 'detail', str(error))}\n")
    print("Verified both saved schedules using the original runtime and factory snapshot.")


if __name__ == "__main__":
    main()
