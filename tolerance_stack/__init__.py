"""Tolerance Stack Copilot: deterministic 1D stack-up engine."""

from .models import Contributor, Stack
from .engine import (
    compare_measured,
    contributions,
    monte_carlo,
    nominal,
    rss,
    statistical,
    what_if,
    worst_case,
)
from .io import load_stack, stack_from_dict

__all__ = [
    "Contributor", "Stack", "compare_measured", "contributions", "monte_carlo",
    "nominal", "rss", "statistical", "what_if", "worst_case", "load_stack", "stack_from_dict",
]
__version__ = "0.1.0"
