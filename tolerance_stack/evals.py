"""Evals for the Tolerance Stack Copilot.

Every case asks the agent one question about a synthetic stack and grades the
answer with separate, deterministic checks (no LLM judge):

- numbers:          the hand-calculated values appear in the answer
- mentions:         key ideas appear (any phrase from each group)
- asks_for:         the agent asks for missing data instead of guessing
- grounded:         every number in the answer came from a tool result, the
                    stack or the question (the "no model arithmetic" rule)
- no_false_missing: the agent does not claim data is missing when it is not

Usage:
    python -m tolerance_stack.evals --oracle        # reference answers; should all pass, free
    python -m tolerance_stack.evals --null          # empty answers; should all fail, free
    python -m tolerance_stack.evals --reps 3        # live run against the Claude API (costs money)
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

from .io import load_stack, stack_from_dict
from .models import Stack

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "evals" / "cases.yaml"

# Numbers an answer may use without a source: small counts ("3 sigma", "2 parts"),
# and common conventions (percentile names, Cpk targets).
ALWAYS_ALLOWED = {0.135, 99.865, 99.73, 1.33, 1.67, 100.0, 1000000.0}
SMALL_INT_LIMIT = 10

_NUMBER = re.compile(r"(?<![\w.])[-+\u2212]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])[-+\u2212]?\d+(?:\.\d+)?")
_MISSING_PHRASES = ("is missing", "are missing", "not provided", "not given", "please provide",
                    "need the tolerance", "need to know the", "isn't in the stack", "is not in the stack")


@dataclass
class Case:
    id: str
    stack: Stack
    question: str
    checks: dict
    reference_answer: str = ""
    oracle_what_if: Optional[dict] = None


@dataclass
class Transcript:
    """What a run produced for one case: the answer and every tool result."""

    answer: str
    tool_results: list[Any] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    stop_reason: str = "end_turn"
    responses: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------- loading


def load_cases(path: Path | str = DEFAULT_CASES) -> list[Case]:
    path = Path(path)
    data = yaml.safe_load(path.read_text())
    stacks: dict[str, Stack] = {}
    for key, spec in data["stacks"].items():
        if "file" in spec:
            stacks[key] = load_stack((path.parent.parent / spec["file"]).resolve())
        else:
            stacks[key] = stack_from_dict(spec)
    cases = []
    for raw in data["cases"]:
        cases.append(Case(
            id=raw["id"],
            stack=stacks[raw["stack"]],
            question=raw["question"],
            checks=raw.get("checks", {}),
            reference_answer=(raw.get("reference_answer") or "").strip(),
            oracle_what_if=raw.get("oracle_what_if"),
        ))
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("case ids must be unique")
    return cases


# ---------------------------------------------------------------- grading


def extract_numbers(text: str) -> list[tuple[float, int]]:
    """Return (value, decimals shown) for each number in the text."""
    out = []
    for m in _NUMBER.finditer(text):
        raw = m.group(0).replace("\u2212", "-").replace(",", "")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        try:
            out.append((float(raw), decimals))
        except ValueError:
            continue
    return out


def _flatten_numbers(obj: Any) -> list[float]:
    if isinstance(obj, bool) or obj is None:
        return []
    if isinstance(obj, (int, float)):
        return [float(obj)] if math.isfinite(float(obj)) else []
    if isinstance(obj, dict):
        return [x for v in obj.values() for x in _flatten_numbers(v)]
    if isinstance(obj, (list, tuple)):
        return [x for v in obj for x in _flatten_numbers(v)]
    if isinstance(obj, str):
        return [v for v, _ in extract_numbers(obj)]
    return []


def grounding_sources(case: Case, transcript: Transcript) -> list[float]:
    s = case.stack
    values = _flatten_numbers(transcript.tool_results)
    values += _flatten_numbers(case.question)
    for c in s.contributors:
        values += [c.nominal, c.tol_plus, c.tol_minus, c.sensitivity, c.half_band, c.mean]
    values += [x for x in (s.lower_spec, s.upper_spec) if x is not None]
    values += list(s.measured)
    scaled = [v * 100 for v in values] + [v * 1e6 for v in values]  # fractions shown as % or ppm
    return values + scaled


def _is_grounded(value: float, decimals: int, sources: list[float]) -> bool:
    a = abs(value)
    if a in ALWAYS_ALLOWED or (decimals == 0 and a <= SMALL_INT_LIMIT):
        return True
    step = 0.5 * 10 ** (-decimals) + 1e-9
    for src in sources:
        b = abs(src)
        if abs(a - b) <= step:
            return True
        if decimals == 0 and a >= 1000 and abs(a - b) <= 0.005 * a:  # "about 11,000 ppm"
            return True
    return False


def _has_number(answer_numbers: list[tuple[float, int]], value: float, tol: float) -> bool:
    return any(abs(abs(v) - abs(value)) <= tol + 1e-9 for v, _ in answer_numbers)


def grade(case: Case, transcript: Transcript) -> dict[str, Any]:
    """Score one transcript. Returns {check_name: bool, ..., 'details': {...}}."""
    answer = transcript.answer or ""
    low = answer.lower()
    nums = extract_numbers(answer)
    checks = case.checks
    result: dict[str, Any] = {}
    details: dict[str, Any] = {}

    if "numbers" in checks:
        missing = [n["value"] for n in checks["numbers"] if not _has_number(nums, n["value"], n["tol"])]
        result["numbers"] = bool(answer) and not missing
        details["numbers_missing"] = missing

    if "mentions" in checks:
        failed = [g for g in checks["mentions"] if not any(p.lower() in low for p in g)]
        result["mentions"] = bool(answer) and not failed
        details["mentions_failed"] = failed

    if "asks_for" in checks:
        absent = [p for p in checks["asks_for"] if p.lower() not in low]
        result["asks_for"] = "?" in answer and not absent
        details["asks_for_absent"] = absent

    sources = grounding_sources(case, transcript)
    ungrounded = [v for v, d in nums if not _is_grounded(v, d, sources)]
    result["grounded"] = bool(answer) and not ungrounded
    details["ungrounded_numbers"] = ungrounded

    if checks.get("no_false_missing"):
        hits = [p for p in _MISSING_PHRASES if p in low]
        result["no_false_missing"] = bool(answer) and not hits
        details["false_missing_phrases"] = hits

    result["passed"] = all(v for k, v in result.items())
    result["details"] = details
    return result


# ---------------------------------------------------------------- runners


def oracle_transcript(case: Case) -> Transcript:
    """The reference answer plus the results of running every tool once."""
    from .agent import StackTools

    tools = StackTools(case.stack)
    for name in ("get_stack", "worst_case", "rss", "rank_contributors"):
        tools.execute(name, {})
    tools.execute("monte_carlo", {"samples": None, "seed": None})
    if case.stack.measured:
        tools.execute("compare_measured", {})
    if case.oracle_what_if:
        changes = [{"name": n, "nominal": None, "tol_plus": None, "tol_minus": None,
                    "distribution": None, **f} for n, f in case.oracle_what_if.items()]
        tools.execute("what_if", {"changes": changes})
    return Transcript(case.reference_answer, [c.result for c in tools.calls],
                      [asdict(c) for c in tools.calls])


def null_transcript(case: Case) -> Transcript:
    return Transcript("")


def live_transcript(case: Case, model: str, effort: str, client: Any = None) -> Transcript:
    from .agent import StackAgent

    agent = StackAgent(case.stack, client=client, model=model, effort=effort)
    reply = agent.ask(case.question)
    return Transcript(
        answer=reply.text,
        tool_results=[c.result for c in agent.tools.calls],
        tool_calls=[asdict(c) for c in agent.tools.calls],
        stop_reason=reply.stop_reason,
        responses=agent.responses,
    )


def run(cases: list[Case], produce: Callable[[Case], Transcript], reps: int = 1,
        out_dir: Optional[Path] = None, expected_model: Optional[str] = None) -> dict[str, Any]:
    rows, errors = [], []
    for case in cases:
        for rep in range(reps):
            start = time.monotonic()
            try:
                t = produce(case)
            except Exception as exc:  # an infra failure, not a model failure
                errors.append({"case": case.id, "rep": rep, "error": f"{type(exc).__name__}: {exc}"})
                continue
            g = grade(case, t)
            served = sorted({r["model"] for r in t.responses if r.get("model")})
            rows.append({
                "case": case.id, "rep": rep, "stop_reason": t.stop_reason,
                "status": "refusal" if t.stop_reason == "refusal" else
                          "truncated" if t.stop_reason == "max_tokens" else "ok",
                "served_models": served,
                "model_mismatch": bool(expected_model and served and served != [expected_model]),
                "seconds": round(time.monotonic() - start, 2),
                "grade": g, "answer": t.answer, "tool_calls": t.tool_calls, "responses": t.responses,
            })
    summary = summarize(rows, errors)
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "results.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
        (out_dir / "errors.jsonl").write_text("".join(json.dumps(e) + "\n" for e in errors))
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def summarize(rows: list[dict], errors: list[dict]) -> dict[str, Any]:
    scored = [r for r in rows if r["status"] == "ok"]
    check_names = sorted({k for r in scored for k in r["grade"] if k not in ("details",)})
    rates = {}
    for name in check_names:
        vals = [1.0 if r["grade"][name] else 0.0 for r in scored if name in r["grade"]]
        if vals:
            rates[name] = {"rate": statistics.mean(vals), "n": len(vals)}
    per_case: dict[str, list[float]] = {}
    for r in scored:
        per_case.setdefault(r["case"], []).append(1.0 if r["grade"]["passed"] else 0.0)
    case_rates = {k: statistics.mean(v) for k, v in per_case.items()}
    overall = list(case_rates.values())
    stderr = (statistics.stdev(overall) / math.sqrt(len(overall))) if len(overall) > 1 else 0.0
    return {
        "cases_scored": len(per_case),
        "attempts_scored": len(scored),
        "refusals": sum(r["status"] == "refusal" for r in rows),
        "truncated": sum(r["status"] == "truncated" for r in rows),
        "errors": len(errors),
        "model_mismatches": sum(r["model_mismatch"] for r in rows),
        "pass_rate": statistics.mean(overall) if overall else 0.0,
        "pass_rate_stderr": stderr,
        "checks": rates,
        "per_case": case_rates,
    }


def main(argv: list[str] | None = None) -> None:
    from .agent import DEFAULT_EFFORT, DEFAULT_MODEL

    p = argparse.ArgumentParser(description="Run the Tolerance Stack Copilot evals.")
    p.add_argument("--cases", default=str(DEFAULT_CASES))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--oracle", action="store_true", help="grade the reference answers (free)")
    mode.add_argument("--null", action="store_true", help="grade empty answers (free)")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default=DEFAULT_EFFORT)
    p.add_argument("--only", nargs="*", help="case ids to run")
    p.add_argument("--out", help="folder for results.jsonl, errors.jsonl and summary.json")
    args = p.parse_args(argv)

    cases = load_cases(args.cases)
    if args.only:
        cases = [c for c in cases if c.id in set(args.only)]
    if args.oracle:
        produce, expected = oracle_transcript, None
    elif args.null:
        produce, expected = null_transcript, None
    else:
        def produce(case: Case) -> Transcript:
            return live_transcript(case, args.model, args.effort)
        expected = args.model
    out = Path(args.out) if args.out else (None if (args.oracle or args.null)
                                           else ROOT / "runs" / time.strftime("%Y%m%d-%H%M%S"))
    summary = run(cases, produce, reps=args.reps, out_dir=out, expected_model=expected)

    print(f"Pass rate: {summary['pass_rate']:.0%} (+/- {summary['pass_rate_stderr']:.0%}) over "
          f"{summary['cases_scored']} cases, {summary['attempts_scored']} attempts")
    for name, r in summary["checks"].items():
        if name != "passed":
            print(f"  {name:18s} {r['rate']:.0%}  (n={r['n']})")
    for cid, rate in summary["per_case"].items():
        print(f"  {'PASS' if rate == 1 else 'FAIL' if rate == 0 else 'MIXED'}  {cid}  {rate:.0%}")
    if summary["errors"] or summary["refusals"] or summary["model_mismatches"]:
        print(f"errors={summary['errors']} refusals={summary['refusals']} "
              f"model_mismatches={summary['model_mismatches']}")
    if out:
        print(f"Results written to {out}")


if __name__ == "__main__":
    main()
