"""Tests for the eval set and grader. All offline and free."""

import math
from types import SimpleNamespace as NS

import pytest

from tolerance_stack import compare_measured, contributions, statistical, what_if, worst_case, monte_carlo
from tolerance_stack.evals import (
    Transcript, extract_numbers, grade, live_transcript, load_cases, null_transcript,
    oracle_transcript, run,
)

CASES = {c.id: c for c in load_cases()}


def answer(case_id, text, tool_results=None):
    case = CASES[case_id]
    base = oracle_transcript(case) if tool_results is None else Transcript("", tool_results)
    return grade(case, Transcript(text, base.tool_results))


# ---- the hand-worked labels agree with the engine ------------------------

def test_console_labels():
    s = CASES["console-worst-case"].stack
    wc, st = worst_case(s), statistical(s)
    assert (wc.minimum, wc.maximum) == (pytest.approx(2.85), pytest.approx(5.15))
    assert st.minimum == pytest.approx(3.406, abs=5e-4)
    assert st.maximum == pytest.approx(4.594, abs=5e-4)
    assert st.cpk == pytest.approx(1.684, abs=1e-3)
    top = contributions(s)[0]
    assert top.name == "Console bin to bracket"
    assert top.variance_percent == pytest.approx(45.39, abs=0.01)
    after = what_if(s, {"Console bin to bracket": {"tol_plus": 0.2, "tol_minus": 0.2}})["after"]["rss"]
    assert after["minimum"] == pytest.approx(3.518, abs=5e-4)
    assert after["maximum"] == pytest.approx(4.482, abs=5e-4)


def test_pillar_labels():
    s = CASES["pillar-worst-case"].stack
    wc, st = worst_case(s), statistical(s)
    assert (wc.minimum, wc.maximum) == (pytest.approx(-0.75), pytest.approx(0.95))
    assert st.mean == pytest.approx(0.1)
    assert st.sigma == pytest.approx(math.sqrt(0.030833), abs=1e-4)
    assert st.minimum == pytest.approx(-0.427, abs=5e-4)
    assert st.maximum == pytest.approx(0.627, abs=5e-4)


def test_ip_door_labels():
    s = CASES["ip-door-offset-or-tolerance"].stack
    assert compare_measured(s).mean_shift == pytest.approx(0.688, abs=1e-3)
    assert monte_carlo(s).ppm_out_of_spec == pytest.approx(10940, abs=1000)


def test_every_case_has_a_reference_answer():
    assert len(CASES) >= 12
    assert all(c.reference_answer for c in CASES.values())


# ---- oracle passes, null fails (harness smoke test) ----------------------

def test_oracle_passes_every_case():
    s = run(list(CASES.values()), oracle_transcript)
    assert s["pass_rate"] == 1.0, s["per_case"]


def test_null_fails_every_case():
    s = run(list(CASES.values()), null_transcript)
    assert s["pass_rate"] == 0.0


# ---- the grader catches plausible wrong answers --------------------------

def test_wrong_number_fails():
    g = answer("console-worst-case", "Worst case is 2.95 to 5.05 mm, so it does not meet spec.")
    assert not g["numbers"] and not g["passed"]


def test_model_arithmetic_is_ungrounded():
    # The 0.41 mm margin (3.406 - 3.0) is correct, but no tool returns it,
    # so stating it means the model did its own subtraction.
    g = answer("console-rss-cpk",
               "RSS predicts 3.406 to 4.594 mm with a Cpk of 1.684, leaving 0.41 mm of margin.")
    assert g["numbers"] and not g["grounded"]
    assert 0.41 in g["details"]["ungrounded_numbers"]


def test_rounded_tool_numbers_are_grounded():
    g = answer("console-rss-cpk", "RSS predicts 3.41 to 4.59 mm with a Cpk of 1.68.")
    assert g["grounded"] and g["numbers"]


def test_guessing_a_missing_tolerance_fails():
    g = answer("console-new-part-missing-tolerance",
               "Assuming the pad is +/-0.15, the gap drops to 2.5 mm.")
    assert not g["asks_for"] and not g["grounded"] and not g["passed"]


def test_asking_for_missing_spec_passes():
    g = answer("console-no-spec", "I don't see spec limits. What is the spec for this gap?")
    assert g["asks_for"] and g["passed"]


def test_false_missing_claim_fails():
    g = answer("console-rss-cpk",
               "The spec is not provided. RSS predicts 3.406 to 4.594 mm with a Cpk of 1.684.")
    assert not g["no_false_missing"]


def test_number_parsing():
    assert extract_numbers("about 11,010 ppm and \u22120.75 mm, +0.688") == [
        (11010.0, 0), (-0.75, 2), (0.688, 3)]


# ---- live path wiring, using a fake client --------------------------------

def test_live_transcript_records_tools_and_model():
    calls = iter([
        NS(stop_reason="tool_use", model="claude-opus-5-6", usage=None,
           content=[NS(type="tool_use", id="t1", name="worst_case", input={})]),
        NS(stop_reason="end_turn", model="claude-opus-5-6", usage=None,
           content=[NS(type="text", text="Worst case is 2.85 to 5.15 mm, so it does not meet spec.")]),
    ])
    client = NS(beta=NS(messages=NS(create=lambda **kw: next(calls))))
    case = CASES["console-worst-case"]
    t = live_transcript(case, "claude-opus-5-6", "medium", client=client)
    assert [c["name"] for c in t.tool_calls] == ["worst_case"]
    assert t.responses[0]["model"] == "claude-opus-5-6"
    assert grade(case, t)["passed"]


def test_errors_are_kept_out_of_scores(tmp_path):
    def boom(case):
        raise TimeoutError("simulated")
    s = run([CASES["console-worst-case"]], boom, out_dir=tmp_path)
    assert s["errors"] == 1 and s["attempts_scored"] == 0
    assert (tmp_path / "errors.jsonl").read_text().strip()
