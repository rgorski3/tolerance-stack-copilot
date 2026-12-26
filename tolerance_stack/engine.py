"""Deterministic stack-up math: worst case, RSS (statistical) and Monte Carlo.

Everything an agent reports as a number should come from these functions,
never from the language model's own arithmetic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np

from .models import Contributor, Stack


@dataclass(frozen=True)
class SpecCheck:
    lower_spec: Optional[float]
    upper_spec: Optional[float]
    meets_spec: Optional[bool]


@dataclass(frozen=True)
class WorstCaseResult:
    nominal: float
    minimum: float
    maximum: float
    spec: SpecCheck

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class StatisticalResult:
    method: str
    mean: float
    sigma: float
    k: float
    minimum: float
    maximum: float
    cp: Optional[float]
    cpk: Optional[float]
    spec: SpecCheck

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MonteCarloResult:
    samples: int
    seed: Optional[int]
    mean: float
    sigma: float
    p0_135: float
    p50: float
    p99_865: float
    observed_min: float
    observed_max: float
    fraction_below_lsl: Optional[float]
    fraction_above_usl: Optional[float]
    ppm_out_of_spec: Optional[float]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Contribution:
    name: str
    sensitivity: float
    half_band: float
    worst_case_percent: float
    variance_percent: float


def _spec_check(stack: Stack, low: float, high: float) -> SpecCheck:
    if stack.lower_spec is None and stack.upper_spec is None:
        return SpecCheck(None, None, None)
    ok = True
    if stack.lower_spec is not None and low < stack.lower_spec:
        ok = False
    if stack.upper_spec is not None and high > stack.upper_spec:
        ok = False
    return SpecCheck(stack.lower_spec, stack.upper_spec, ok)


def _contributor_extremes(c: Contributor) -> tuple[float, float]:
    """Return (low, high) contribution of one link to the result."""
    a = c.sensitivity * (c.nominal - c.tol_minus)
    b = c.sensitivity * (c.nominal + c.tol_plus)
    return (min(a, b), max(a, b))


def nominal(stack: Stack) -> float:
    return math.fsum(c.sensitivity * c.nominal for c in stack.contributors)


def worst_case(stack: Stack) -> WorstCaseResult:
    """Arithmetic stack: every contributor at its worst limit at the same time."""
    lows, highs = zip(*(_contributor_extremes(c) for c in stack.contributors))
    low, high = math.fsum(lows), math.fsum(highs)
    return WorstCaseResult(nominal(stack), low, high, _spec_check(stack, low, high))


def _capability(stack: Stack, mean: float, sigma: float) -> tuple[Optional[float], Optional[float]]:
    if sigma == 0:
        return None, None
    lsl, usl = stack.lower_spec, stack.upper_spec
    cp = (usl - lsl) / (6 * sigma) if lsl is not None and usl is not None else None
    sides = []
    if usl is not None:
        sides.append((usl - mean) / (3 * sigma))
    if lsl is not None:
        sides.append((mean - lsl) / (3 * sigma))
    cpk = min(sides) if sides else None
    return cp, cpk


def statistical(stack: Stack, k: float = 3.0) -> StatisticalResult:
    """Root-sum-square stack.

    Combines each contributor's standard deviation (from its tolerance band and
    distribution) and reports mean +/- k sigma. When every contributor is a
    symmetric normal tolerance at 3 sigma and k=3, the half-range equals the
    classic RSS formula sqrt(sum((s_i * t_i)^2)).
    """
    mean = math.fsum(c.sensitivity * c.mean for c in stack.contributors)
    sigma = math.sqrt(math.fsum((c.sensitivity * c.sigma) ** 2 for c in stack.contributors))
    low, high = mean - k * sigma, mean + k * sigma
    cp, cpk = _capability(stack, mean, sigma)
    return StatisticalResult("rss", mean, sigma, k, low, high, cp, cpk, _spec_check(stack, low, high))


def rss(stack: Stack, k: float = 3.0) -> StatisticalResult:
    return statistical(stack, k)


def sample(stack: Stack, samples: int = 100_000, seed: Optional[int] = 0) -> np.ndarray:
    """Draw Monte Carlo samples of the stack result."""
    if samples < 1:
        raise ValueError("samples must be positive")
    rng = np.random.default_rng(seed)
    total = np.zeros(samples)
    for c in stack.contributors:
        if c.distribution == "uniform":
            draws = rng.uniform(c.nominal - c.tol_minus, c.nominal + c.tol_plus, samples)
        else:
            draws = rng.normal(c.mean, c.sigma, samples)
        total += c.sensitivity * draws
    return total


def monte_carlo(stack: Stack, samples: int = 100_000, seed: Optional[int] = 0) -> MonteCarloResult:
    values = sample(stack, samples, seed)
    lsl, usl = stack.lower_spec, stack.upper_spec
    below = float(np.mean(values < lsl)) if lsl is not None else None
    above = float(np.mean(values > usl)) if usl is not None else None
    ppm = None
    if below is not None or above is not None:
        ppm = ((below or 0.0) + (above or 0.0)) * 1e6
    p_lo, p_mid, p_hi = np.percentile(values, [0.135, 50.0, 99.865])
    return MonteCarloResult(
        samples=samples,
        seed=seed,
        mean=float(values.mean()),
        sigma=float(values.std(ddof=1)) if samples > 1 else 0.0,
        p0_135=float(p_lo),
        p50=float(p_mid),
        p99_865=float(p_hi),
        observed_min=float(values.min()),
        observed_max=float(values.max()),
        fraction_below_lsl=below,
        fraction_above_usl=above,
        ppm_out_of_spec=ppm,
    )


def contributions(stack: Stack) -> list[Contribution]:
    """Rank contributors by how much of the variation they drive.

    ``variance_percent`` is each link's share of the RSS variance, which is
    what usually tells you where tightening a tolerance or fixing a fixture
    pays off. ``worst_case_percent`` is its share of the worst-case range.
    """
    wc_terms = [abs(c.sensitivity) * c.half_band for c in stack.contributors]
    var_terms = [(c.sensitivity * c.sigma) ** 2 for c in stack.contributors]
    wc_total, var_total = math.fsum(wc_terms), math.fsum(var_terms)
    rows = [
        Contribution(
            name=c.name,
            sensitivity=c.sensitivity,
            half_band=c.half_band,
            worst_case_percent=100.0 * w / wc_total if wc_total else 0.0,
            variance_percent=100.0 * v / var_total if var_total else 0.0,
        )
        for c, w, v in zip(stack.contributors, wc_terms, var_terms)
    ]
    return sorted(rows, key=lambda r: r.variance_percent, reverse=True)


@dataclass(frozen=True)
class MeasuredComparison:
    count: int
    measured_mean: float
    measured_sigma: Optional[float]
    predicted_mean: float
    predicted_sigma: float
    mean_shift: float
    sigma_ratio: Optional[float]
    measured_cpk: Optional[float]


def compare_measured(stack: Stack, measured: Optional[list[float]] = None) -> MeasuredComparison:
    """Compare measured gap or flush readings with the RSS prediction.

    A large ``mean_shift`` points at a nominal or build problem (fixture
    setting, locator offset); a ``sigma_ratio`` well above 1 points at a
    contributor varying more than its tolerance assumes.
    """
    data = np.asarray(measured if measured is not None else stack.measured, dtype=float)
    if data.size == 0:
        raise ValueError("no measured values to compare")
    pred = statistical(stack)
    m = float(data.mean())
    s = float(data.std(ddof=1)) if data.size > 1 else None
    cpk = None
    if s:
        _, cpk = _capability(stack, m, s)
    return MeasuredComparison(
        count=int(data.size),
        measured_mean=m,
        measured_sigma=s,
        predicted_mean=pred.mean,
        predicted_sigma=pred.sigma,
        mean_shift=m - pred.mean,
        sigma_ratio=(s / pred.sigma) if s is not None and pred.sigma else None,
        measured_cpk=cpk,
    )


def what_if(stack: Stack, changes: dict[str, dict]) -> dict:
    """Apply changes to named contributors and report before/after results.

    ``changes`` maps a contributor name to fields to replace, for example
    ``{"Hinge setting": {"tol_plus": 0.3, "tol_minus": 0.3}}``.
    """
    new = stack
    for name, fields in changes.items():
        new = new.replace_contributor(name, **fields)
    return {
        "before": {"worst_case": worst_case(stack).to_dict(), "rss": statistical(stack).to_dict()},
        "after": {"worst_case": worst_case(new).to_dict(), "rss": statistical(new).to_dict()},
        "stack": new,
    }
