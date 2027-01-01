"""On how many years is the dashboard's 95% band too narrow (ADR-281, amendment 1)?

    uv run python scripts/gam_dashboard_short_series.py     # about 12 minutes on four cores

ADR-281 measured the band of the page's improvement on 5, 6, 8 and 30 years. With yearly effects of
1%, and many deaths, the band of the last year, where the projection starts, held the truth 72%,
74%, 83% and 88% of the time. The page is to warn where there are too few years, and those figures
leave open what it should say at 7, at 3 and 4 (which need a smaller ``k``), and with few deaths or
on amounts. This fills the gap, with ADR-281's draws, fits and scores, and new seeds.

Closed-form truth, not ``mgcv`` parity. Prints Markdown. The settings, seeds and rule below were
committed before the first run, with ADR-281's figures known. Before that a few draws on seeds 1 and
2 served to see that the fits work and how long they take. They also showed that coverage need not
rise steadily with the years, so the rule takes the largest count of years below the limit.
"""

import argparse
import itertools
import multiprocessing
import os
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from typing import Final, NamedTuple

import numpy as np
from gam_dashboard_year_effect import (
    CLAIM,
    GROUPS,
    HIT,
    QUANTITIES,
    SERIES,
    SLOPE,
    TODAY,
    Scores,
    Series,
    draw,
    formula,
    score,
    underlying,
)

from polaris_re.analytics.experience_contract import NOTABLE_VARIATION
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError
from polaris_re.core.verification import evidence_headline
from polaris_re.dashboard.views.gam_fit_section import prepare_frame, run_gam_request

# --- fixed before the first run -----------------------------------------------------------------

YEARS: Final = (3, 4, 5, 6, 7, 8)
"""Three is the least with a year effect. The page's formula needs five: on 3 and 4 the ``k`` of
the year is lowered to their number, as the page's refusal tells the user to."""
MORE_YEARS: Final = (9, 10, 12, 15)
"""Added after the first run, before the second. The first run answered 8, the most it had tried
(0.785, standard error 0.015), so it could not show where the warning should stop. Same seeds and
same rule, for the rule's own series: ``--years 9 10 12 15 --deaths "many deaths"``. The answer is
the larger of the two runs'."""
KINDS: Final[dict[str, tuple[float, bool]]] = {
    "many deaths": (5.0e5, False),
    "few deaths": (1.0e4, False),
    "amounts": (5.0e5, True),
}
"""Deaths a year, and whether on amounts. ADR-281's settings, with a variance of twice the mean."""
EFFECTS_USED: Final = ("none", *HIT)
MODELS: Final = {SLOPE: "with the year effects", TODAY: "without them"}
SEEDS: Final = tuple(20270200 + i for i in range(100))
"""Not used by an earlier study. Two truths a seed."""

# Rule. The page warns on N calendar years or fewer, where N is the largest number of years on which
# the band of the last year holds the truth less than 80% of the time: wrong more than four times as
# often as the 5% it claims. That is for the page's formula, with many deaths, on average over the
# three effects of 1%, the two truths and the age groups.
MIN_COVERAGE: Final = 0.80


class Case(NamedTuple):
    kind: str
    n_years: int
    effect: str
    truth: str
    seed: int

    @property
    def series(self) -> str:
        return f"{self.n_years} years, {self.kind}"


# ``draw`` reads its series by name. Spawned workers import this module, so they have these too.
for _kind, _n in itertools.product(KINDS, (*YEARS, *MORE_YEARS)):
    _deaths, _amount = KINDS[_kind]
    SERIES[f"{_n} years, {_kind}"] = Series(2020 - _n, 2019, _deaths, 2.0, _amount)


def page_formula(model: str, amount: bool, n_years: int) -> str:
    text = formula(model, amount)
    if n_years >= 5:
        return text
    return text.replace(
        's(calendar_year, bs="cr", k=5)', f's(calendar_year, bs="cr", k={n_years})'
    ).replace(
        'ti(attained_age, calendar_year, bs="cr")',
        f'ti(attained_age, calendar_year, bs="cr", k=c(5, {n_years}))',
    )


def measure(case: Case) -> dict[str, Scores | None]:
    warnings.simplefilter("ignore")
    amount = KINDS[case.kind][1]
    basis = "amount" if amount else "count"
    data = prepare_frame(draw(case.series, case.effect, case.truth, case.seed), basis)
    true = -underlying(case.truth, np.arange(2020 - case.n_years, 2020))
    family = "quasipoisson"
    if not amount:  # the family that the page tells the user to choose
        start = run_gam_request(data, page_formula(TODAY, False, case.n_years), "poisson", "gam")
        if start.fit is not None and start.fit.dispersion.pearson <= NOTABLE_VARIATION:
            family = "poisson"
    out: dict[str, Scores | None] = {}
    for model in MODELS:
        run = run_gam_request(data, page_formula(model, amount, case.n_years), family, "gam")
        try:
            out[model] = score(run, data, true, basis)
        except (PolarisComputationError, PolarisValidationError):
            out[model] = None
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    parser.add_argument("--first-seed", type=int, default=SEEDS[0])
    parser.add_argument("--seeds", type=int, default=len(SEEDS), help="Fewer, to try the script.")
    parser.add_argument(
        "--years", type=int, nargs="+", choices=(*YEARS, *MORE_YEARS), default=list(YEARS)
    )
    parser.add_argument("--deaths", nargs="+", choices=tuple(KINDS), default=list(KINDS))
    args = parser.parse_args()
    seeds = range(args.first_seed, args.first_seed + args.seeds)
    truths = ("declining", "slow change")
    cases = [
        Case(*c) for c in itertools.product(args.deaths, args.years, EFFECTS_USED, truths, seeds)
    ]
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    results: dict[Case, dict[str, Scores | None]] = {}
    with ProcessPoolExecutor(args.workers, multiprocessing.get_context("spawn")) as pool:
        for case, out in zip(cases, pool.map(measure, cases, chunksize=8), strict=True):
            results[case] = out
            if len(results) % 1000 == 0:
                print(f"{len(results)} of {len(cases)} draws", file=sys.stderr, flush=True)

    def summary(
        kind: str, n: int, effects: tuple[str, ...], model: str, quantity: str
    ) -> tuple[float, float, float, float]:
        """Error in points, coverage, its standard error over the draws, and half-width."""
        fits = [
            results[Case(kind, n, *c)][model] for c in itertools.product(effects, truths, seeds)
        ]
        rows = np.array(
            [np.mean([f[g, quantity] for g in GROUPS], axis=0) for f in fits if f is not None]
        )
        mse, cover, half = rows.mean(axis=0)
        sem = rows[:, 1].std(ddof=1) / len(rows) ** 0.5
        return 100.0 * float(mse) ** 0.5, float(cover), float(sem), 100.0 * float(half)

    print(evidence_headline(CLAIM))
    print(
        "\nError (RMS) in percentage points of annual improvement / coverage of the 95% band (its "
        f"standard error over the draws) / its half-width. `gam`, {2 * len(seeds)} draws an effect."
    )
    groups = {"yearly effects of 1%": HIT, "none": ("none",)}
    for model, name in MODELS.items():
        print(f"\nThe page's formula {name}:\n")
        print(
            "| deaths | years | "
            + " | ".join(f"{q}, {g}" for g in groups for q in QUANTITIES)
            + " |"
        )
        print("|---" * (2 + len(groups) * len(QUANTITIES)) + "|")
        for kind, n in itertools.product(args.deaths, args.years):
            cells = []
            for effects, quantity in itertools.product(groups.values(), QUANTITIES):
                err, cover, sem, half = summary(kind, n, effects, model, quantity)
                cells.append(f"{err:.2f} / {cover:.3f} ({sem:.3f}) / {half:.2f}")
            print(f"| {kind} | {n} | " + " | ".join(cells) + " |")
        lost = sum(out[model] is None for out in results.values())
        print(f"\nFits that failed or did not converge: {lost} of {len(results)}.")

    low = [
        n
        for n in args.years
        if summary("many deaths", n, HIT, SLOPE, "last year")[1] < MIN_COVERAGE
    ]
    print(f"\nRule: warn on {max(low, default=0)} years or fewer.")


if __name__ == "__main__":
    main()
