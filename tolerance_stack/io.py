"""Load stacks from YAML or CSV, and write them back out."""

from __future__ import annotations

import csv
import io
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
        raise ValueError(f"unknown contributor fields: {sorted(map(str, unknown))}")
    missing = {"name", "nominal", "tol_plus"} - {k for k, v in row.items() if v not in (None, "")}
    if missing:
        raise ValueError(f"contributor {row.get('name', '?')!r} is missing {sorted(missing)}")
    kwargs = {k: v for k, v in row.items() if v not in (None, "")}
    for key in ("nominal", "tol_plus", "tol_minus", "sensitivity", "sigma_level"):
        if key in kwargs:
            kwargs[key] = float(kwargs[key])
    return Contributor(**kwargs)


def _limit(value) -> float | None:
    return None if value in (None, "") else float(value)


def stack_from_dict(data: dict) -> Stack:
    spec = data.get("spec", {}) or {}
    return Stack(
        name=data["name"],
        description=data.get("description", ""),
        units=data.get("units", "mm"),
        lower_spec=_limit(spec.get("lower")),
        upper_spec=_limit(spec.get("upper")),
        synthetic=bool(data.get("synthetic", True)),
        contributors=tuple(_contributor(dict(r)) for r in data["contributors"]),
        measured=tuple(float(x) for x in data.get("measured", []) or []),
    )


def stack_to_dict(stack: Stack) -> dict:
    """The inverse of ``stack_from_dict``, leaving out values that are defaults."""
    rows = []
    for c in stack.contributors:
        row = {"name": c.name, "nominal": c.nominal, "tol_plus": c.tol_plus}
        if c.tol_minus != c.tol_plus:
            row["tol_minus"] = c.tol_minus
        row["sensitivity"] = c.sensitivity
        if c.distribution != "normal":
            row["distribution"] = c.distribution
        if c.sigma_level != 3.0:
            row["sigma_level"] = c.sigma_level
        if c.note:
            row["note"] = c.note
        rows.append(row)

    data: dict = {"name": stack.name, "synthetic": stack.synthetic, "units": stack.units}
    if stack.description:
        data["description"] = stack.description
    spec = {k: v for k, v in (("lower", stack.lower_spec), ("upper", stack.upper_spec)) if v is not None}
    if spec:
        data["spec"] = spec
    data["contributors"] = rows
    if stack.measured:
        data["measured"] = list(stack.measured)
    return data


def parse_csv(text: str, name: str) -> Stack:
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    return Stack(name=name, contributors=tuple(_contributor(r) for r in rows))


def load_stack(path: str | Path) -> Stack:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        return stack_from_dict(yaml.safe_load(path.read_text(encoding="utf-8-sig")))
    if suffix == ".csv":
        return parse_csv(path.read_text(encoding="utf-8-sig"), path.stem)
    raise ValueError(f"unsupported file type: {path.suffix}")
