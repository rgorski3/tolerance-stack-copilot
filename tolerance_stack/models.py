"""Data model for a one-dimensional tolerance stack."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal, Optional

Distribution = Literal["normal", "uniform"]


@dataclass(frozen=True)
class Contributor:
    """One link in the stack.

    ``nominal`` is the contributor's nominal value along the stack direction.
    ``tol_plus`` and ``tol_minus`` are both given as positive numbers, so a
    dimension of 10 +0.2/-0.1 is ``nominal=10, tol_plus=0.2, tol_minus=0.1``.
    ``sensitivity`` is the factor that maps this contributor onto the result:
    +1 or -1 for a simple loop, other values for lever or angle effects.
    ``sigma_level`` says how many standard deviations the tolerance band
    represents for a normal distribution (3 is the usual assumption).
    For ``uniform`` the band is treated as the full range of the distribution.
    """

    name: str
    nominal: float
    tol_plus: float
    tol_minus: Optional[float] = None
    sensitivity: float = 1.0
    distribution: Distribution = "normal"
    sigma_level: float = 3.0
    note: str = ""

    def __post_init__(self) -> None:
        if self.tol_minus is None:
            object.__setattr__(self, "tol_minus", self.tol_plus)
        if self.tol_plus < 0 or self.tol_minus < 0:
            raise ValueError(f"{self.name}: tolerances must be given as positive numbers")
        if self.distribution not in ("normal", "uniform"):
            raise ValueError(f"{self.name}: unknown distribution {self.distribution!r}")
        if self.sigma_level <= 0:
            raise ValueError(f"{self.name}: sigma_level must be positive")

    @property
    def mean(self) -> float:
        """Centre of the tolerance band (differs from nominal when asymmetric)."""
        return self.nominal + (self.tol_plus - self.tol_minus) / 2.0

    @property
    def half_band(self) -> float:
        """Half the width of the tolerance band, i.e. the equivalent +/- tolerance."""
        return (self.tol_plus + self.tol_minus) / 2.0

    @property
    def sigma(self) -> float:
        """Standard deviation implied by the tolerance band and distribution."""
        if self.distribution == "uniform":
            return self.half_band / 3.0 ** 0.5
        return self.half_band / self.sigma_level

    def with_changes(self, **changes) -> "Contributor":
        return replace(self, **changes)


@dataclass(frozen=True)
class Stack:
    """A closed loop of contributors that produces one gap, flush or offset."""

    name: str
    contributors: tuple[Contributor, ...]
    lower_spec: Optional[float] = None
    upper_spec: Optional[float] = None
    units: str = "mm"
    description: str = ""
    synthetic: bool = True
    measured: tuple[float, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.contributors:
            raise ValueError("a stack needs at least one contributor")
        names = [c.name for c in self.contributors]
        if len(set(names)) != len(names):
            raise ValueError("contributor names must be unique")
        if (
            self.lower_spec is not None
            and self.upper_spec is not None
            and self.lower_spec > self.upper_spec
        ):
            raise ValueError("lower_spec is above upper_spec")
        object.__setattr__(self, "contributors", tuple(self.contributors))
        object.__setattr__(self, "measured", tuple(self.measured))

    def get(self, name: str) -> Contributor:
        for c in self.contributors:
            if c.name == name:
                return c
        raise KeyError(f"no contributor named {name!r}")

    def replace_contributor(self, name: str, **changes) -> "Stack":
        self.get(name)  # raises if missing
        new = tuple(c.with_changes(**changes) if c.name == name else c for c in self.contributors)
        return replace(self, contributors=new)
