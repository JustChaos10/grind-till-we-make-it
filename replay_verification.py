"""Fingerprint the scheduling runtime and the actual scenario result."""

import ast
from dataclasses import asdict
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import platform

import ortools

# Version 2 records whether the saved search can be reproduced exactly.
REPLAY_VERIFICATION_VERSION = 2


def _fingerprint(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return "sha256:" + sha256(encoded).hexdigest()


def _code_structure(source: str) -> str:
    """The module's syntax tree without docstrings, comments, formatting or line numbers.

    Editing a comment or docstring then leaves saved runs verifiable; any change
    to code, including string constants other than docstrings, does not.
    """
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant)                     and isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
    return ast.dump(tree, include_attributes=False)


@lru_cache(maxsize=1)
def solver_runtime() -> str:
    root = Path(__file__).parent
    files = (
        "baseline.py", "domain.py", "factory_validation.py", "main.py", "models.py", "plant_transfers.py",
        "provenance.py", "replay_verification.py", "schedule_utils.py", "solver.py", "transport_capacity.py",
        "validator.py",
    )
    return _fingerprint({
        "sources": {name: _code_structure((root / name).read_text(encoding="utf-8")) for name in files},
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
