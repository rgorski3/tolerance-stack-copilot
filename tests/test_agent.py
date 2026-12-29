"""Agent loop tests with a scripted fake client: no network, no API key."""

import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from tolerance_stack import load_stack, worst_case, contributions
from tolerance_stack.agent import TOOLS, FALLBACK_BETA, StackAgent, StackTools

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ip_to_door_gap.yaml"


def text(t):
    return NS(type="text", text=t)


def tool_use(id_, name, input_=None):
    return NS(type="tool_use", id=id_, name=name, input=input_ or {})


def resp(stop_reason, *content):
    return NS(stop_reason=stop_reason, content=list(content))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        # copy the message list as it was at call time
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


@pytest.fixture
def stack():
    return load_stack(EXAMPLE)


def walk(schema):
    yield schema
    for sub in schema.get("properties", {}).values():
        yield from walk(sub)
    if "items" in schema:
        yield from walk(schema["items"])


def test_tool_schemas_are_strict():
    for tool in TOOLS:
        assert tool["strict"] is True
        for node in walk(tool["input_schema"]):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])


def test_tools_return_engine_numbers(stack):
    tools = StackTools(stack)
    out, err = tools.execute("worst_case", {})
    assert not err
    assert json.loads(out)["maximum"] == pytest.approx(worst_case(stack).maximum)
    out, _ = tools.execute("rank_contributors", {})
    assert json.loads(out)[0]["name"] == contributions(stack)[0].name
    out, _ = tools.execute("monte_carlo", {"samples": 5000, "seed": None})
    assert json.loads(out)["samples"] == 5000
    assert [c.name for c in tools.calls] == ["worst_case", "rank_contributors", "monte_carlo"]


def test_what_if_drops_null_fields(stack):
    tools = StackTools(stack)
    name = "Door hinge setting on body (fitting fixture)"
    out, err = tools.execute("what_if", {"changes": [
        {"name": name, "nominal": None, "tol_plus": 0.3, "tol_minus": 0.3, "distribution": None}]})
    assert not err
    data = json.loads(out)
    assert data["changes"] == {name: {"tol_plus": 0.3, "tol_minus": 0.3}}
    assert data["after"]["rss"]["sigma"] < data["before"]["rss"]["sigma"]


def test_tool_errors_are_reported_not_raised(stack):
    tools = StackTools(stack)
    _, err = tools.execute("what_if", {"changes": [
        {"name": "No such part", "nominal": None, "tol_plus": 0.1, "tol_minus": None, "distribution": None}]})
    assert err
    _, err = tools.execute("not_a_tool", {})
    assert err
    assert all(c.is_error for c in tools.calls)


def test_compare_measured_without_data_is_an_error(stack):
    from dataclasses import replace
    tools = StackTools(replace(stack, measured=()))
    out, err = tools.execute("compare_measured", {})
    assert err and "no measured" in json.loads(out)["error"]


def test_loop_runs_parallel_tools_and_returns_text(stack):
    client = FakeClient([
        resp("tool_use", text("Checking the stack."),
             tool_use("t1", "worst_case"), tool_use("t2", "rank_contributors")),
        resp("end_turn", text("The hinge setting drives the most variation.")),
    ])
    agent = StackAgent(stack, client=client)
    reply = agent.ask("What drives the gap?")
    assert reply.text == "The hinge setting drives the most variation."
    assert reply.stop_reason == "end_turn"
    # both results go back in ONE user message, matched by id
    second = client.requests[1]["messages"]
    results = second[-1]["content"]
    assert second[-1]["role"] == "user"
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    req = client.requests[0]
    assert req["fallbacks"] == "default" and req["betas"] == [FALLBACK_BETA]
    assert req["output_config"] == {"effort": "medium"}
    assert "thinking" not in req


def test_schema_failure_is_discarded_and_retried(stack):
    client = FakeClient([
        resp("schema_enforcement_failed", tool_use("bad", "worst_case")),
        resp("end_turn", text("ok")),
    ])
    agent = StackAgent(stack, client=client)
    assert agent.ask("hi").text == "ok"
    assert agent.tools.calls == []  # the discarded call never ran
    assert len(client.requests) == 2


def test_refusal_is_returned(stack):
    agent = StackAgent(stack, client=FakeClient([resp("refusal")]))
    reply = agent.ask("hi")
    assert reply.stop_reason == "refusal" and reply.text


def test_conversation_keeps_history(stack):
    client = FakeClient([resp("end_turn", text("one")), resp("end_turn", text("two"))])
    agent = StackAgent(stack, client=client)
    agent.ask("first")
    agent.ask("second")
    roles = [m["role"] for m in client.requests[1]["messages"]]
    assert roles == ["user", "assistant", "user"]
