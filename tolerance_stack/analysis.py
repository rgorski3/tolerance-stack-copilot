"""One call that runs a whole stack and returns plain data.

Used by the web UI. Every number comes from ``engine``; this module only
gathers them and states what they mean.
"""

from __future__ import annotations

import math
from dataclasses import asdict

import numpy as np

from .engine import (
    compare_measured,
    contributions,
    monte_carlo,
    sample,
    statistical,
    worst_case,
)
from .models import Stack

CPK_CAPABLE = 1.33
CPK_MARGINAL = 1.0
SHIFT_LIMIT_SIGMAS = 1.0   # mean shift beyond this many predicted sigma is called out
SPREAD_LIMIT_RATIO = 1.25  # measured / predicted sigma beyond this is called out
_LARGEST = 1e12


def check_numbers(stack: Stack) -> None:
    """Reject NaN, infinity and absurd magnitudes before they reach the math."""
    values = [v for v in (stack.lower_spec, stack.upper_spec) if v is not None]
    values += list(stack.measured)
    for c in stack.contributors:
        values += [c.nominal, c.tol_plus, c.tol_minus, c.sensitivity, c.sigma_level]
    if not all(math.isfinite(v) and abs(v) <= _LARGEST for v in values):
        raise ValueError("every value must be a finite number")


def _verdict(stack: Stack, st) -> dict:
    if stack.lower_spec is None and stack.upper_spec is None:
        return {
            "level": "none",
            "headline": "No spec limits set",
            "detail": "Enter a lower or upper limit to get pass or fail, Cpk and ppm.",
        }
    cpk = st.cpk
    if cpk is None:  # no variation at all
        ok = st.spec.meets_spec
        return {
            "level": "good" if ok else "critical",
            "headline": "In spec" if ok else "Out of spec",
            "detail": "The stack has no variation, so there is no Cpk.",
        }
    if cpk >= CPK_CAPABLE:
        level, headline = "good", "Predicted to hold spec"
        detail = f"Predicted Cpk {cpk:.2f} is at or above {CPK_CAPABLE}."
    elif cpk >= CPK_MARGINAL:
        level, headline = "warning", "Marginal against spec"
        detail = f"Predicted Cpk {cpk:.2f} is below {CPK_CAPABLE}."
    else:
        level, headline = "critical", "Predicted to miss spec"
        detail = f"Predicted Cpk {cpk:.2f} is below {CPK_MARGINAL:.1f}."
    return {"level": level, "headline": headline, "detail": detail}


def _findings(stack: Stack, wc, m) -> list[str]:
    u = stack.units
    out = []
    if wc.spec.meets_spec is False:
        out.append(
            f"Worst case runs {wc.minimum:.3f} to {wc.maximum:.3f} {u}, outside the spec limits."
        )
    elif wc.spec.meets_spec:
        out.append("Even the worst case stays inside the spec limits.")
    if m is None:
        return out

    if abs(m.mean_shift) > SHIFT_LIMIT_SIGMAS * m.predicted_sigma:
        side = "above" if m.mean_shift > 0 else "below"
        out.append(
            f"Measured mean runs {abs(m.mean_shift):.3f} {u} {side} the prediction. That points at a "
            "nominal or build problem, such as a fixture setting or locator offset."
        )
    else:
        out.append(f"Measured mean is close to the prediction ({m.mean_shift:+.3f} {u}).")

    if m.sigma_ratio is not None:
        if m.sigma_ratio > SPREAD_LIMIT_RATIO:
            out.append(
                f"Measured spread is {m.sigma_ratio:.2f} times the prediction. A contributor is "
                "varying more than its tolerance assumes."
            )
        else:
            out.append(
                f"Measured spread is {m.sigma_ratio:.2f} times the prediction, "
                "within what the stack allows for."
            )
    if m.count < 10:
        out.append(f"Only {m.count} measured parts, so treat the comparison as a first look.")
    return out


def _parts_out_of_spec(stack: Stack) -> int | None:
    lsl, usl = stack.lower_spec, stack.upper_spec
    if lsl is None and usl is None:
        return None
    return sum(
        1 for x in stack.measured
        if (lsl is not None and x < lsl) or (usl is not None and x > usl)
    )


def analyze(stack: Stack, samples: int = 100_000, seed: int = 0, bins: int = 60) -> dict:
    check_numbers(stack)
    wc = worst_case(stack)
    st = statistical(stack)
    mc = monte_carlo(stack, samples, seed)
    counts, edges = np.histogram(sample(stack, samples, seed), bins=bins)

    m = compare_measured(stack) if stack.measured else None
    measured = None
    if m is not None:
        measured = {**asdict(m), "out_of_spec": _parts_out_of_spec(stack), "values": list(stack.measured)}

    return {
        "units": stack.units,
        "verdict": _verdict(stack, st),
        "findings": _findings(stack, wc, m),
        "worst_case": wc.to_dict(),
        "rss": st.to_dict(),
        "monte_carlo": mc.to_dict(),
        "histogram": {"edges": edges.tolist(), "counts": counts.tolist()},
        "contributions": [asdict(r) for r in contributions(stack)],
        "measured": measured,
    }
