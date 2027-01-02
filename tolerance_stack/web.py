"""Local web UI: python -m tolerance_stack.web

Serves only on this computer (127.0.0.1). Stack files you open are read in
memory and are not saved or sent anywhere.
"""

from __future__ import annotations

import argparse
import socket
import threading
import webbrowser
from pathlib import Path

import yaml
from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .analysis import analyze, check_numbers
from .io import parse_csv, stack_from_dict, stack_to_dict
from .models import Stack

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
EXAMPLE = HERE.parent / "examples" / "ip_to_door_gap.yaml"
MAX_CONTRIBUTORS = 500
MAX_MEASURED = 100_000

app = FastAPI(title="Tolerance Stack Copilot")
# Refuse requests addressed to any other host name (guards against DNS rebinding).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _build(make) -> Stack:
    """Run a stack constructor and turn bad input into a readable 422."""
    try:
        stack = make()
        check_numbers(stack)
        if len(stack.contributors) > MAX_CONTRIBUTORS or len(stack.measured) > MAX_MEASURED:
            raise ValueError("the stack is too large")
        return stack
    except KeyError as e:
        raise HTTPException(422, f"the stack has no {e} entry") from e
    except (ValueError, TypeError, AttributeError, yaml.YAMLError) as e:
        raise HTTPException(422, str(e)) from e


def _payload(stack: Stack) -> dict:
    """The full stack with every field filled in, which is what the page edits."""
    return {
        "name": str(stack.name),
        "description": str(stack.description),
        "units": str(stack.units),
        "synthetic": stack.synthetic,
        "spec": {"lower": stack.lower_spec, "upper": stack.upper_spec},
        "contributors": [
            {
                "name": str(c.name),
                "nominal": c.nominal,
                "tol_plus": c.tol_plus,
                "tol_minus": c.tol_minus,
                "sensitivity": c.sensitivity,
                "distribution": c.distribution,
                "sigma_level": c.sigma_level,
                "note": str(c.note),
            }
            for c in stack.contributors
        ],
        "measured": list(stack.measured),
    }


def _parse(filename: str, text: str) -> Stack:
    path = Path(filename)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        # A CSV has no way to say its data is synthetic, so do not label it that way.
        parsed = parse_csv(text, path.stem)
        return stack_from_dict({**stack_to_dict(parsed), "synthetic": False})
    if suffix in (".yaml", ".yml"):
        data = yaml.safe_load(text)
        if not isinstance(data, dict):
            raise ValueError("the file does not contain a stack")
        return stack_from_dict({"synthetic": False, **data})
    raise ValueError("choose a .yaml, .yml or .csv file")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/example")
def example() -> dict:
    if not EXAMPLE.is_file():
        raise HTTPException(404, "the example file is not installed")
    return _payload(_build(lambda: _parse(EXAMPLE.name, EXAMPLE.read_text(encoding="utf-8"))))


@app.post("/api/parse")
def parse(filename: str = Body(...), text: str = Body(...)) -> dict:
    return _payload(_build(lambda: _parse(filename, text)))


@app.post("/api/analyze")
def analyze_stack(data: dict = Body(...)) -> dict:
    return analyze(_build(lambda: stack_from_dict(data)))


@app.post("/api/export", response_class=PlainTextResponse)
def export(data: dict = Body(...)) -> str:
    stack = _build(lambda: stack_from_dict(data))
    return yaml.safe_dump(stack_to_dict(stack), sort_keys=False, allow_unicode=True)


def _free_port(first: int, tries: int = 20) -> int:
    for port in range(first, first + tries):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise SystemExit(f"no free port between {first} and {first + tries - 1}")


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    p = argparse.ArgumentParser(description="Open the tolerance stack UI in your browser.")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)

    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    print(f"Tolerance Stack Copilot is running at {url}  (press Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
