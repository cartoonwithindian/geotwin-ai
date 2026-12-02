"""Load and enforce the JSON contracts shared with Agent 2.

All schemas live in ``contracts/``. External ``$ref`` values use stable
``https://geotwin.ai/schemas/...`` identifiers and are resolved from a local
registry, so validation never requires network access.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource

from core.config import REPO_ROOT
from core.errors import InvalidInputError

SCHEMA_DIR = REPO_ROOT / "contracts"
SCHEMA_FILES = {
    "location": "location.schema.json",
    "building": "building.schema.json",
    "research": "research.schema.json",
    "model_job": "model_job.schema.json",
    "progress": "progress.schema.json",
}


@lru_cache(maxsize=1)
def _load_schemas() -> dict[str, dict[str, Any]]:
    schemas: dict[str, dict[str, Any]] = {}
    for name, filename in SCHEMA_FILES.items():
        path = SCHEMA_DIR / filename
        with path.open("r", encoding="utf-8") as handle:
            schemas[name] = json.load(handle)
    return schemas


@lru_cache(maxsize=1)
def _validators() -> dict[str, Draft202012Validator]:
    schemas = _load_schemas()
    resources = []
    for schema in schemas.values():
        schema_id = schema.get("$id")
        if not schema_id:
            raise RuntimeError("Every contract schema must declare an $id")
        resources.append((schema_id, Resource.from_contents(schema)))
    registry = Registry().with_resources(resources)
    return {
        name: Draft202012Validator(schema, registry=registry)
        for name, schema in schemas.items()
    }


def schema(name: str) -> dict[str, Any]:
    """Return a loaded schema by short name."""
    try:
        return _load_schemas()[name]
    except KeyError as exc:
        raise InvalidInputError(f"Unknown contract schema {name!r}.") from exc


def validate_contract(name: str, instance: Any) -> None:
    """Validate ``instance``; raise ``InvalidInputError`` with a JSON path."""
    validator = _validators()[name]
    errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.path))
    if not errors:
        return
    error: ValidationError = errors[0]
    path = "$" + "".join(
        f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path
    )
    raise InvalidInputError(
        f"Contract validation failed for {name}: {error.message}",
        details={"schema": name, "path": path, "validator": error.validator},
    )


def contract_errors(name: str, instance: Any) -> list[str]:
    """Non-raising variant used by tests and the export validator."""
    validator = _validators()[name]
    messages = []
    for error in sorted(validator.iter_errors(instance), key=lambda error: list(error.path)):
        path = "$" + "".join(
            f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path
        )
        messages.append(f"{path}: {error.message}")
    return messages
