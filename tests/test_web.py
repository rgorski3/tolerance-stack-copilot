"""The web UI must report the same numbers as the engine."""

import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from tolerance_stack import load_stack, monte_carlo, statistical, stack_from_dict, worst_case
from tolerance_stack.web import app

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ip_to_door_gap.yaml"


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture
def example(client):
    return client.get("/api/example").json()


def test_page_and_assets_are_served(client):
    assert "Tolerance Stack Copilot" in client.get("/").text
    for asset in ("app.css", "app.js"):
        assert client.get(f"/static/{asset}").status_code == 200


def test_analysis_matches_engine(client, example):
    r = client.post("/api/analyze", json=example).json()
    s = load_stack(EXAMPLE)
    assert r["worst_case"]["maximum"] == pytest.approx(worst_case(s).maximum)
    assert r["rss"]["cpk"] == pytest.approx(statistical(s).cpk)
    assert r["monte_carlo"]["ppm_out_of_spec"] == pytest.approx(monte_carlo(s).ppm_out_of_spec)
    assert sum(r["histogram"]["counts"]) == 100_000
    assert r["verdict"]["level"] == "critical"
    # Two of the example's readings (5.27 and 5.04) are above the 5.0 limit.
    assert r["measured"]["out_of_spec"] == 2
    assert any("above the prediction" in line for line in r["findings"])


def test_stack_without_spec_or_measurements(client):
    data = {"name": "x", "contributors": [{"name": "a", "nominal": 1, "tol_plus": 0.1}]}
    r = client.post("/api/analyze", json=data).json()
    assert r["verdict"]["level"] == "none"
    assert r["measured"] is None


@pytest.mark.parametrize("field, value, message", [
    ("tol_plus", "", "missing"),
    ("tol_plus", -1, "positive"),
    ("nominal", float("inf"), "finite"),
])
def test_bad_values_get_a_readable_error(client, example, field, value, message):
    example["contributors"][0][field] = value
    # The client will not encode infinity, so send the raw text.
    response = client.post(
        "/api/analyze", content=json.dumps(example), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_open_csv_is_not_labelled_synthetic(client):
    text = "name,nominal,tol_plus,sensitivity\nhousing,20,0.1,1\npart,12,0.2,-1\n"
    r = client.post("/api/parse", json={"filename": "mine.csv", "text": text}).json()
    assert r["name"] == "mine"
    assert r["synthetic"] is False
    assert len(r["contributors"]) == 2


@pytest.mark.parametrize("filename, text", [
    ("x.txt", "name: x"),
    ("x.yaml", "just a sentence"),
    ("x.yaml", "name: [unclosed"),
    ("x.yaml", "name: x"),
])
def test_unreadable_files_are_rejected(client, filename, text):
    assert client.post("/api/parse", json={"filename": filename, "text": text}).status_code == 422


def test_saved_yaml_reopens_as_the_same_stack(client, example):
    example["contributors"][0]["tol_minus"] = 0.1
    text = client.post("/api/export", json=example).text
    assert stack_from_dict(yaml.safe_load(text)) == stack_from_dict(example)


def test_other_host_names_are_refused():
    outsider = TestClient(app, base_url="http://attacker.example")
    assert outsider.get("/").status_code == 400
