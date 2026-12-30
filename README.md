# Tolerance Stack Copilot

An AI assistant for dimensional quality engineers working launch issues: describe a gap,
flush or offset problem, give it the stack, and it runs the math, ranks what drives the
variation, tries what-if fixes and drafts the write-up.

**All data in this repo is synthetic or from textbook-style hand calculations.** No real
drawings, fixtures, VSA models or measurement data from any company are used.

## Status

| Phase | What | State |
|---|---|---|
| 1 | Stack engine: worst case, RSS, Monte Carlo, contributions, what-if, measured vs predicted | done |
| 2 | Claude agent with tool use over the engine | next |
| 3 | Evals: answers must match hand calculations; no invented tolerances | planned |
| 4 | FastAPI + Docker + MCP server + simple UI | UI and API done; Docker and MCP planned |
| 5 | Case study write-up and demo video | planned |

Later add-ons: reading GD&T callouts from drawings and checking them against a fixture
check plan; searching past launch issues.

## Design rule

The language model never does arithmetic. Every number it reports comes from a call into
`tolerance_stack`, which is plain, tested Python.

## Quick start

```bash
pip install -e ".[dev]"
pytest
python -m tolerance_stack examples/ip_to_door_gap.yaml
```

## The UI

```bash
python -m tolerance_stack.web
```

Or double-click `start_ui.bat` on Windows. It opens in your browser and runs only on your
computer. You can open a YAML or CSV stack, edit any value to try a fix, compare against
measured parts and save the result as YAML. Press Ctrl+C (or close the window) to stop it.

## Example (synthetic)

`examples/ip_to_door_gap.yaml` is a made-up launch issue: the IP-to-door trim gap
(spec 3.0 to 5.0 mm) is running large on launch builds.

```
Worst case: nominal 4.000, range 1.100 to 6.900 mm  meets spec: False
RSS (+/-3 sigma): mean 4.000, sigma 0.3930, range 2.821 to 5.179 mm  predicted Cpk: 0.85
Monte Carlo (100,000 samples): ... out of spec: 11,010 ppm

Contributors ranked by share of variance:
   25.9%  Door hinge setting on body (fitting fixture)
   18.0%  Body side hinge mount to IP mount (body in white)
   ...

Measured (20 parts): mean 4.688, sigma 0.2735
  mean shift vs prediction: +0.688 mm; sigma ratio: 0.70
```

Reading: the measured spread is *inside* what the stack predicts, but the mean is shifted
about 0.7 mm large. That points at a build or fixture offset (for example the hinge
setting fixture or a locator) rather than a tolerance that needs tightening.

## Stack file format

```yaml
name: ...
units: mm
spec: {lower: 3.0, upper: 5.0}
contributors:
  - name: Door hinge setting on body
    nominal: 0.0
    tol_plus: 0.6        # tol_minus defaults to tol_plus
    sensitivity: 1       # +1 / -1 for a simple loop; other values for levers
    distribution: normal # or uniform
    sigma_level: 3       # tolerance band = +/-3 sigma
measured: [4.8, 4.9, ...]  # optional
```

CSV with the same contributor columns also works.

## Methods

- **Worst case**: every contributor at its limit at once.
- **RSS**: combines each contributor's standard deviation (band / sigma_level for normal,
  half-band / sqrt(3) for uniform), reports mean +/- 3 sigma and predicted Cp/Cpk.
  Asymmetric tolerances shift the mean to the centre of the band.
- **Monte Carlo**: samples each contributor and reports percentiles and ppm out of spec.
- **Contributions**: each contributor's share of the RSS variance and of the worst-case range.
