"""Fingerprint the scheduling runtime and the actual scenario result."""

from dataclasses import asdict
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import platform

import ortools


def _fingerprint(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return "sha256:" + sha256(encoded).hexdigest()


@lru_cache(maxsize=1)
def solver_runtime() -> str:
    root = Path(__file__).parent
    files = (
        "baseline.py", "domain.py", "factory_validation.py", "main.py", "models.py",
        "provenance.py", "replay_verification.py", "schedule_utils.py", "solver.py", "validator.py",
    )
    return _fingerprint({
        "sources": {name: (root / name).read_text(encoding="utf-8") for name in files},
        "python": platform.python_version(),
        "ortools": ortools.__version__,
        "system": platform.system(),
        "machine": platform.machine(),
    })


def schedule_result_fingerprint(result) -> str:
    operations = sorted(result.operations, key=lambda row: (row.work_order_id, row.stage))
    return _fingerprint({
        "operations": [asdict(operation) for operation in operations],
        "metrics": {name: value for name, value in result.metrics.items() if name != "solver_wall_time_seconds"},
        "completion_hours": result.completion_hours,
        "late_order_ids": sorted(result.late_order_ids),
        "explanations": result.explanations,
    })
