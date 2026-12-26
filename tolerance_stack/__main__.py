"""Command line report: python -m tolerance_stack examples/ip_to_door_gap.yaml"""

from __future__ import annotations

import argparse

from . import compare_measured, contributions, load_stack, monte_carlo, statistical, worst_case


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Run a 1D tolerance stack.")
    p.add_argument("path", help="stack file (.yaml or .csv)")
    p.add_argument("--samples", type=int, default=100_000)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args(argv)

    s = load_stack(args.path)
    u = s.units
    print(f"{s.name}{'  [SYNTHETIC DATA]' if s.synthetic else ''}")
    if s.lower_spec is not None or s.upper_spec is not None:
        print(f"Spec: {s.lower_spec} to {s.upper_spec} {u}")
    wc = worst_case(s)
    print(f"\nWorst case: nominal {wc.nominal:.3f}, range {wc.minimum:.3f} to {wc.maximum:.3f} {u}"
          f"  meets spec: {wc.spec.meets_spec}")
    st = statistical(s)
    cpk = f"{st.cpk:.2f}" if st.cpk is not None else "n/a"
    print(f"RSS (+/-3 sigma): mean {st.mean:.3f}, sigma {st.sigma:.4f}, range {st.minimum:.3f} to "
          f"{st.maximum:.3f} {u}  predicted Cpk: {cpk}")
    mc = monte_carlo(s, args.samples, args.seed)
    ppm = f"{mc.ppm_out_of_spec:,.0f}" if mc.ppm_out_of_spec is not None else "n/a"
    print(f"Monte Carlo ({mc.samples:,} samples): mean {mc.mean:.3f}, sigma {mc.sigma:.4f}, "
          f"0.135-99.865% {mc.p0_135:.3f} to {mc.p99_865:.3f} {u}  out of spec: {ppm} ppm")

    print("\nContributors ranked by share of variance:")
    for r in contributions(s):
        print(f"  {r.variance_percent:5.1f}%  {r.name}  (+/-{r.half_band:g}, sens {r.sensitivity:g})")

    if s.measured:
        m = compare_measured(s)
        print(f"\nMeasured ({m.count} parts): mean {m.measured_mean:.3f}, sigma {m.measured_sigma:.4f}")
        print(f"  mean shift vs prediction: {m.mean_shift:+.3f} {u}; sigma ratio: {m.sigma_ratio:.2f}")


if __name__ == "__main__":
    main()
