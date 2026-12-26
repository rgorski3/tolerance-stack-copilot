"""Checks against hand calculations. Expected values are worked out in the comments."""

import math
from pathlib import Path

import pytest

from tolerance_stack import (
    Contributor, Stack, compare_measured, contributions, load_stack,
    monte_carlo, statistical, stack_from_dict, what_if, worst_case,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ip_to_door_gap.yaml"


def simple_stack(**spec):
    # Gap = 20 - 12 - 5 = 3.0, tolerances +/-0.1, +/-0.2, +/-0.2 (normal, 3 sigma)
    return Stack(
        name="simple",
        contributors=(
            Contributor("housing", 20.0, 0.1),
            Contributor("part A", 12.0, 0.2, sensitivity=-1),
            Contributor("part B", 5.0, 0.2, sensitivity=-1),
        ),
        **spec,
    )


def test_worst_case_is_sum_of_tolerances():
    # 0.1 + 0.2 + 0.2 = 0.5 around a nominal of 3.0
    r = worst_case(simple_stack())
    assert r.nominal == pytest.approx(3.0)
    assert r.minimum == pytest.approx(2.5)
    assert r.maximum == pytest.approx(3.5)


def test_rss_matches_classic_formula():
    # sqrt(0.1^2 + 0.2^2 + 0.2^2) = sqrt(0.09) = 0.3
    r = statistical(simple_stack())
    assert r.mean == pytest.approx(3.0)
    assert r.sigma == pytest.approx(0.1)
    assert r.minimum == pytest.approx(2.7)
    assert r.maximum == pytest.approx(3.3)


def test_capability_from_rss():
    # Spec 2.6..3.4, sigma 0.1 -> Cp = 0.8 / 0.6 = 1.333, centred so Cpk = Cp
    r = statistical(simple_stack(lower_spec=2.6, upper_spec=3.4))
    assert r.cp == pytest.approx(4 / 3)
    assert r.cpk == pytest.approx(4 / 3)
    assert r.spec.meets_spec is True
    assert worst_case(simple_stack(lower_spec=2.6, upper_spec=3.4)).spec.meets_spec is False


def test_asymmetric_tolerance_shifts_mean():
    # 10 +0.3/-0.1: limits 9.9..10.3, band centre 10.1, equivalent +/-0.2
    c = Contributor("bracket", 10.0, tol_plus=0.3, tol_minus=0.1)
    s = Stack("asym", (c,))
    wc = worst_case(s)
    assert (wc.minimum, wc.maximum) == (pytest.approx(9.9), pytest.approx(10.3))
    assert c.mean == pytest.approx(10.1)
    assert c.half_band == pytest.approx(0.2)
    assert statistical(s).mean == pytest.approx(10.1)


def test_negative_sensitivity_flips_limits():
    # -1 * (10 +0.3/-0.1) contributes -10.3 .. -9.9
    s = Stack("neg", (Contributor("bracket", 10.0, 0.3, 0.1, sensitivity=-1),))
    wc = worst_case(s)
    assert wc.minimum == pytest.approx(-10.3)
    assert wc.maximum == pytest.approx(-9.9)


def test_lever_sensitivity_scales_contribution():
    # A 2:1 lever doubles both the nominal effect and the tolerance effect
    s = Stack("lever", (Contributor("pivot", 1.0, 0.1, sensitivity=2.0),))
    wc = worst_case(s)
    assert wc.nominal == pytest.approx(2.0)
    assert wc.maximum - wc.minimum == pytest.approx(0.4)


def test_uniform_sigma():
    # Uniform over +/-t has sigma t / sqrt(3)
    c = Contributor("wrap", 1.2, 0.3, distribution="uniform")
    assert c.sigma == pytest.approx(0.3 / math.sqrt(3))


def test_monte_carlo_agrees_with_rss():
    s = simple_stack(lower_spec=2.7, upper_spec=3.3)
    mc = monte_carlo(s, samples=200_000, seed=1)
    assert mc.mean == pytest.approx(3.0, abs=0.002)
    assert mc.sigma == pytest.approx(0.1, rel=0.01)
    # +/-3 sigma limits -> about 2,700 ppm out of spec for a normal result
    assert mc.ppm_out_of_spec == pytest.approx(2700, rel=0.1)


def test_monte_carlo_is_reproducible():
    s = simple_stack()
    assert monte_carlo(s, 1000, seed=5) == monte_carlo(s, 1000, seed=5)


def test_contributions_rank_and_sum():
    rows = contributions(simple_stack())
    # variances 0.01 : 0.04 : 0.04 -> 11.1%, 44.4%, 44.4%
    assert sum(r.variance_percent for r in rows) == pytest.approx(100.0)
    assert rows[-1].name == "housing"
    assert rows[-1].variance_percent == pytest.approx(100 / 9)
    assert rows[0].worst_case_percent == pytest.approx(40.0)


def test_what_if_tightening_reduces_spread():
    # Tightening part A to +/-0.1: sqrt(0.01 + 0.01 + 0.04) = 0.245
    result = what_if(simple_stack(), {"part A": {"tol_plus": 0.1, "tol_minus": 0.1}})
    assert result["after"]["rss"]["maximum"] - 3.0 == pytest.approx(math.sqrt(0.06))
    assert result["before"]["rss"]["maximum"] - 3.0 == pytest.approx(0.3)


def test_what_if_unknown_contributor_raises():
    with pytest.raises(KeyError):
        what_if(simple_stack(), {"not there": {"tol_plus": 0.1}})


def test_missing_tolerance_is_rejected_not_guessed():
    data = {"name": "x", "contributors": [{"name": "a", "nominal": 1.0}]}
    with pytest.raises(ValueError, match="missing"):
        stack_from_dict(data)


def test_bad_inputs_rejected():
    with pytest.raises(ValueError):
        Contributor("a", 1.0, -0.1)
    with pytest.raises(ValueError):
        Stack("dup", (Contributor("a", 1, 0.1), Contributor("a", 2, 0.1)))
    with pytest.raises(ValueError):
        Stack("spec", (Contributor("a", 1, 0.1),), lower_spec=2, upper_spec=1)


def test_example_case_study():
    s = load_stack(EXAMPLE)
    assert s.synthetic
    wc = worst_case(s)
    assert wc.nominal == pytest.approx(4.0)
    # 0.4+0.3+0.6+0.5+0.5+0.4+0.2 = 2.9
    assert wc.maximum - wc.nominal == pytest.approx(2.9)
    top = contributions(s)[0]
    assert top.name.startswith("Door hinge setting")
    m = compare_measured(s)
    # Measured spread is inside the prediction but the mean runs about 0.7 mm large:
    # points at a build or fixture offset rather than a tolerance problem.
    assert m.mean_shift == pytest.approx(0.688, abs=0.001)
    assert m.sigma_ratio < 1.0
