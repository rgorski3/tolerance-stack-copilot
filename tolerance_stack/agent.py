"""Claude agent over the stack engine.

The model reasons and explains; every number comes from a tool call into the
deterministic engine. The loop is a plain Messages API tool loop so each tool
call can be logged and checked by the evals.

Run:
    python -m tolerance_stack.agent examples/ip_to_door_gap.yaml
    python -m tolerance_stack.agent examples/ip_to_door_gap.yaml "Why is the gap running large?"
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from .engine import compare_measured, contributions, monte_carlo, statistical, what_if, worst_case
from .io import load_stack
from .models import Stack

DEFAULT_MODEL = os.environ.get("TOLERANCE_COPILOT_MODEL", "claude-opus-5-6")
DEFAULT_EFFORT = os.environ.get("TOLERANCE_COPILOT_EFFORT", "medium")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_STEPS = 25

SYSTEM_PROMPT = """\
You are a dimensional quality engineer's assistant for automotive launch issues
(gap, flush and offset problems on interior and exterior fits).

You work on one tolerance stack that the engineer has loaded. Use the tools to
look at it and to run every calculation.

Rules:
- Every number you state about the stack (ranges, sigma, Cpk, ppm, percentages,
  shifts) must come from a tool result in this conversation. Do not do arithmetic
  yourself, not even simple sums; call a tool instead.
- If a tolerance, nominal, sensitivity or spec the engineer asks about is not in
  the stack, say what is missing and ask for it. Never assume a value.
- Say which method a number comes from: worst case, RSS, or Monte Carlo.
- When measured data is present, separate a mean shift (points at a build,
  fixture, locator or nominal problem) from excess spread (points at a
  contributor varying more than its tolerance assumes).
- Recommend concrete next checks an engineer could do on the floor: which
  fixture, locator, datum or part to measure, and what reading would confirm or
  rule out each cause.
- Keep answers short and practical. Use the stack's units.
- The stack data may be synthetic; do not present it as real vehicle data.
"""

_NO_INPUT = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_stack",
        "description": "Return the loaded stack: name, description, units, spec limits, "
        "every contributor (nominal, plus/minus tolerance, sensitivity, distribution) "
        "and how many measured readings exist.",
        "input_schema": _NO_INPUT,
        "strict": True,
    },
    {
        "name": "worst_case",
        "description": "Worst-case (arithmetic) stack: nominal, minimum and maximum result "
        "with every contributor at its limit, and whether that range meets spec.",
        "input_schema": _NO_INPUT,
        "strict": True,
    },
    {
        "name": "rss",
        "description": "Statistical root-sum-square stack: mean, sigma, mean +/- 3 sigma "
        "range, predicted Cp and Cpk, and whether the range meets spec.",
        "input_schema": _NO_INPUT,
        "strict": True,
    },
    {
        "name": "monte_carlo",
        "description": "Monte Carlo simulation of the stack: mean, sigma, 0.135/50/99.865 "
        "percentiles and predicted ppm outside spec. Defaults: 100000 samples, seed 0.",
        "input_schema": {
            "type": "object",
            "properties": {
                "samples": {"type": ["integer", "null"], "description": "Number of samples, or null for the default."},
                "seed": {"type": ["integer", "null"], "description": "Random seed, or null for the default."},
            },
            "required": ["samples", "seed"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "rank_contributors",
        "description": "Rank contributors by their share of the RSS variance and of the "
        "worst-case range. Use this to find what drives the variation.",
        "input_schema": _NO_INPUT,
        "strict": True,
    },
    {
        "name": "what_if",
        "description": "Try changes to named contributors (tolerance, nominal or distribution) "
        "and get worst-case and RSS results before and after. Does not change the "
        "loaded stack. Use null for any field to leave it unchanged.",
        "input_schema": {
            "type": "object",
            "properties": {
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Exact contributor name from get_stack."},
                            "nominal": {"type": ["number", "null"]},
                            "tol_plus": {"type": ["number", "null"], "description": "Positive number."},
                            "tol_minus": {"type": ["number", "null"], "description": "Positive number."},
                            "distribution": {"type": ["string", "null"], "enum": ["normal", "uniform", None]},
                        },
                        "required": ["name", "nominal", "tol_plus", "tol_minus", "distribution"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["changes"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "compare_measured",
        "description": "Compare the stack's measured readings with the RSS prediction: "
        "measured mean and sigma, mean shift, sigma ratio and measured Cpk.",
        "input_schema": _NO_INPUT,
        "strict": True,
    },
]


class ToolError(Exception):
    """A tool call that the engine could not run; reported back to the model."""


@dataclass
class ToolCall:
    name: str
    input: dict
    result: Any
    is_error: bool


@dataclass
class StackTools:
    """Runs tool calls against one loaded stack and keeps a log of them."""

    stack: Stack
    calls: list[ToolCall] = field(default_factory=list)

    def execute(self, name: str, tool_input: dict) -> tuple[str, bool]:
        try:
            result = self._dispatch(name, tool_input or {})
            is_error = False
        except (ToolError, KeyError, ValueError, TypeError) as exc:
            result = {"error": str(exc)}
            is_error = True
        self.calls.append(ToolCall(name, dict(tool_input or {}), result, is_error))
        return json.dumps(result, default=float), is_error

    def _dispatch(self, name: str, tool_input: dict) -> Any:
        s = self.stack
        if name == "get_stack":
            return {
                "name": s.name,
                "description": s.description,
                "units": s.units,
                "lower_spec": s.lower_spec,
                "upper_spec": s.upper_spec,
                "synthetic": s.synthetic,
                "measured_count": len(s.measured),
                "contributors": [asdict(c) for c in s.contributors],
            }
        if name == "worst_case":
            out = worst_case(s).to_dict()
            out["range_width"] = out["maximum"] - out["minimum"]
            return out
        if name == "rss":
            out = statistical(s).to_dict()
            out["half_range"] = out["k"] * out["sigma"]
            out["range_width"] = out["maximum"] - out["minimum"]
            return out
        if name == "monte_carlo":
            samples = tool_input.get("samples") or 100_000
            seed = tool_input.get("seed")
            if samples > 2_000_000:
                raise ToolError("samples is limited to 2,000,000")
            return monte_carlo(s, samples, 0 if seed is None else seed).to_dict()
        if name == "rank_contributors":
            return [asdict(r) for r in contributions(s)]
        if name == "what_if":
            changes: dict[str, dict] = {}
            for change in tool_input.get("changes", []):
                fields = {k: v for k, v in change.items() if k != "name" and v is not None}
                if not fields:
                    raise ToolError(f"no fields to change for {change.get('name')!r}")
                changes[change["name"]] = fields
            if not changes:
                raise ToolError("what_if needs at least one change")
            out = what_if(s, changes)
            out.pop("stack")
            out["changes"] = changes
            return out
        if name == "compare_measured":
            if not s.measured:
                raise ToolError("this stack has no measured readings")
            return asdict(compare_measured(s))
        raise ToolError(f"unknown tool {name!r}")


@dataclass
class AgentReply:
    text: str
    stop_reason: str
    steps: int


class StackAgent:
    """A multi-turn conversation about one stack."""

    def __init__(self, stack: Stack, client: Any = None, model: str = DEFAULT_MODEL,
                 effort: str = DEFAULT_EFFORT, use_fallbacks: bool = True):
        if client is None:
            import anthropic  # imported here so the engine works without the SDK

            client = anthropic.Anthropic()
        self.client = client
        self.model = model
        self.effort = effort
        self.use_fallbacks = use_fallbacks
        self.tools = StackTools(stack)
        self.messages: list[dict[str, Any]] = []
        # one entry per API response: served model, stop reason, token usage
        self.responses: list[dict[str, Any]] = []

    def _request(self) -> Any:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=self.messages,
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},
        )
        if self.use_fallbacks:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return self.client.beta.messages.create(**kwargs)

    def ask(self, question: str) -> AgentReply:
        self.messages.append({"role": "user", "content": question})
        retried_schema = False
        for step in range(1, MAX_STEPS + 1):
            response = self._request()
            reason = response.stop_reason
            usage = getattr(response, "usage", None)
            self.responses.append({
                "model": getattr(response, "model", None),
                "stop_reason": reason,
                "usage": usage.to_dict() if hasattr(usage, "to_dict") else usage,
            })

            if reason == "schema_enforcement_failed" and not retried_schema:
                retried_schema = True  # discard this response and run none of its calls
                continue
            if reason == "pause_turn":
                self.messages.append({"role": "assistant", "content": response.content})
                continue
            if reason != "tool_use":
                self.messages.append({"role": "assistant", "content": response.content})
                text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                if reason == "refusal":
                    text = text or "The model declined to answer this request."
                return AgentReply(text, reason, step)

            self.messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                content, is_error = self.tools.execute(block.name, block.input)
                result = {"type": "tool_result", "tool_use_id": block.id, "content": content}
                if is_error:
                    result["is_error"] = True
                results.append(result)
            self.messages.append({"role": "user", "content": results})
        raise RuntimeError(f"agent did not finish within {MAX_STEPS} steps")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Chat with the Tolerance Stack Copilot about a stack file.")
    p.add_argument("path", help="stack file (.yaml or .csv)")
    p.add_argument("question", nargs="?", help="ask one question and exit")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default=DEFAULT_EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--show-tools", action="store_true", help="print each tool call")
    args = p.parse_args(argv)

    agent = StackAgent(load_stack(args.path), model=args.model, effort=args.effort)

    def answer(q: str) -> None:
        start = len(agent.tools.calls)
        reply = agent.ask(q)
        if args.show_tools:
            for call in agent.tools.calls[start:]:
                flag = " (error)" if call.is_error else ""
                print(f"  [tool] {call.name} {json.dumps(call.input)}{flag}")
        print(f"\n{reply.text}\n")

    if args.question:
        answer(args.question)
        return
    print("Ask about the stack. Empty line or Ctrl+C to quit.")
    try:
        while q := input("> ").strip():
            answer(q)
    except (EOFError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    main()
