"""Load stacks from YAML or CSV files."""

from __future__ import annotations

import csv
from pathlib import Path

import yaml

from .models import Contributor, Stack

_CONTRIBUTOR_FIELDS = {
    "name", "nominal", "tol_plus", "tol_minus", "sensitivity",
    "distribution", "sigma_level", "note",
}


def _contributor(row: dict) -> Contributor:
    unknown = set(row) - _CONTRIBUTOR_FIELDS
    if unknown:
        raise ValueError(f"unknown contributor fields: {sorted(unknown)}")
    missing = {"name", "nominal", "tol_plus"} - {k for k, v in row.items() if v not in (None, "")}
    if missing:
        raise ValueError(f"contributor {row.get('name', '?')!r} is missing {sorted(missing)}")
    kwargs = {k: v for k, v in row.items() if v not in (None, "")}
    for key in ("nominal", "tol_plus", "tol_minus", "sensitivity", "sigma_level"):
        if key in kwargs:
            kwargs[key] = float(kwargs[key])
    return Contributor(**kwargs)


def stack_from_dict(data: dict) -> Stack:
    spec = data.get("spec", {}) or {}
    return Stack(
        name=data["name"],
        description=data.get("description", ""),
        units=data.get("units", "mm"),
        lower_spec=spec.get("lower"),
        upper_spec=spec.get("upper"),
        synthetic=bool(data.get("synthetic", True)),
        contributors=tuple(_contributor(dict(r)) for r in data["contributors"]),
        measured=tuple(float(x) for x in data.get("measured", []) or []),
    )


def load_stack(path: str | Path) -> Stack:
    path = Path(path)
    if path.suffix.lower() in (".yaml", ".yml"):
        return stack_from_dict(yaml.safe_load(path.read_text()))
    if path.suffix.lower() == ".csv":
        with path.open(newline="") as f:
            rows = list(csv.DictReader(f))
        return Stack(name=path.stem, contributors=tuple(_contributor(r) for r in rows))
    raise ValueError(f"unsupported file type: {path.suffix}")
