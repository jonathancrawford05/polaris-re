"""Does a year effect help the dashboard's default formula (ADR-281)?

    uv run python scripts/gam_dashboard_year_effect.py     # about 15 minutes on four cores

The page's formula has no term for a good or bad year, so its improvement, and the rate that its
projection starts from, follow single years. ``fit_improvement`` has two random effects for that
(ADR-278, ADR-279). But the page is not that model: its splines are smaller (``k`` of 8 for age, 5
for the year and 5 by 5 for the interaction), and it can fit with ``bam``. A year smooth that
small follows single years less, so the earlier results need not carry over. Three formulas are
fitted to the same draws, through the page's own functions:

- *today*, the page's formula before ADR-281;
- *equal*, with ``s(year_effect, bs="re")``;
- *slope*, with ``s(year_effect, bs="re", by=age_slope)`` as well.

The improvement is scored by age group against the underlying improvement, which leaves the year
effects out. Closed-form truth, not ``mgcv`` parity. Prints Markdown. The settings, seeds, bounds
and rules below were committed before the first run. A miss is a result. Before that, a pilot of a
few draws on seeds 1 and 2 served to see that the fits work and how long they take, and it
changed no setting, bound or rule.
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
import polars as pl
from gam_year_effect_by_age import AGES, GROUPS, yearly_effects

from polaris_re.analytics.experience_contract import NOTABLE_VARIATION
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)
from polaris_re.dashboard.views.gam_fit_section import (
    GamRunResult,
    prepare_frame,
    run_gam_request,
)
from polaris_re.gam.effects import improvement_surface
from polaris_re.gam.fit_report import mask_surface

# --- fixed before the first run -----------------------------------------------------------------

TERMS: Final[dict[str, str]] = {
    "today": "",
    "equal": 's(year_effect, bs="re") + ',
    "slope": 's(year_effect, bs="re") + s(year_effect, bs="re", by=age_slope) + ',
}
TODAY, EQUAL, SLOPE = TERMS
ENGINES: Final = ("gam", "bam")


class Series(NamedTuple):
    first: int
    last: int
    deaths_a_year: float
    variation: float
    """Variance over mean of the number of deaths in a cell."""
    amount: bool = False


SERIES: Final[dict[str, Series]] = {
    "30 years, large": Series(1990, 2019, 5.0e5, 5.0),
    "8 years, large": Series(2012, 2019, 5.0e5, 2.0),
    "8 years, small": Series(2012, 2019, 1.0e4, 2.0),
    "8 years, amounts": Series(2012, 2019, 5.0e5, 2.0, amount=True),
    "6 years, large": Series(2014, 2019, 5.0e5, 2.0),
    "5 years, large": Series(2015, 2019, 5.0e5, 2.0),
}
"""The first three are those of ADR-279's first test. Five years is the least that the page's
formula takes, because its year smooth has ``k=5``. For amounts each death has a policy size from a
gamma distribution with a coefficient of variation of 1.5, around 100,000."""
MAIN: Final = ("30 years, large", "8 years, large")

EFFECTS: Final[dict[str, tuple[str, float, tuple[str, ...]]]] = {
    "none": ("equal", 0.0, ("declining", "slow change")),
    "equal, 1%": ("equal", 0.01, ("declining", "slow change")),
    "older, 1%": ("older", 0.01, ("declining", "slow change")),
    "separate, 1%": ("separate", 0.01, ("declining", "slow change")),
    "none, sudden change": ("equal", 0.0, ("sudden change",)),
    "equal, 1%, sudden change": ("equal", 0.01, ("sudden change",)),
}
"""How a year's effect varies by age, the standard deviation of its size on log deaths, and the
truths. The patterns are ADR-279's. The page's small splines can follow the first two truths. They
cannot follow the sudden change on 30 years (ADR-267), so there the year effects could take the
trend for good and bad years, and that is why it is here."""
UNEQUAL: Final = ("older, 1%", "separate, 1%")
HIT: Final = ("equal, 1%", *UNEQUAL)

SEEDS: Final = tuple(20270000 + i for i in range(40))
"""Not used by an earlier study."""
QUANTITIES: Final = ("single years", "last year")

# The family is the one the page tells the user to choose: counts start as poisson, and when that
# leaves a dispersion above 1.1 the page says to choose quasipoisson (ADR-276). Decided once a draw,
# with today's formula and gam. Amounts start as quasipoisson. For the 8-year series with many
# deaths, the poisson fit of a user who leaves that advice is scored too, outside the rules.
#
# Rules, for a candidate against a reference on the same draws. A cell is an engine, a series, an
# effect, an age group and a quantity.
# 1. Benefit: over the two main series, both engines, the three effects of 1% and all groups and
#    quantities, the error is at least 10% lower on average (the geometric mean of the ratios) and
#    the coverage at least 5 points higher on average.
# 2. Harm, over every cell: a cell is worse if the error is more than 1.10 times the reference's and
#    more than 0.02 points higher, or if coverage is below 85% and more than 3 points below the
#    reference's; each only beyond 2 standard errors, over the draws, of the difference. Rule 2 is
#    broken if more than 2% of the cells are worse, or if any is much worse: an error over 1.25
#    times and more than 0.02 points higher, or coverage more than 10 points lower and below 85%,
#    beyond the same 2 standard errors. ADR-279 let a single cell of 240 decide, which chance does.
#    Rule 2 is also broken if a fit fails where the reference's does not.
# 3. A candidate that meets rules 1 and 2 against today's formula is recommended. If both are:
#    slope, which is what the rest of the product fits, unless it breaks rule 2 against equal.
MAX_RATIO, MAX_RISE, MIN_COVERAGE, MAX_LOSS = 1.10, 0.02, 0.85, 0.03
MUCH_RATIO, MUCH_LOSS = 1.25, 0.10
MAX_SHARE_WORSE: Final = 0.02


def underlying(truth: str, years: np.ndarray) -> np.ndarray:
    """``-log(1 - MI)`` on ``AGES`` by ``years[1:]``."""
    age, year = np.meshgrid(AGES.astype(np.float64), years[1:].astype(np.float64), indexing="ij")
    if truth == "declining":
        return 0.030 - 0.0004 * (age - 40.0)
    middle = 0.5 * float(years[0] + years[-1])
    width = 1.0 if truth == "sudden change" else (years.size - 1) / 5.0
    return 0.025 - 0.020 / (1.0 + np.exp(-(year - middle) / width))


CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes the underlying improvement from a closed form; each formula "
        "computes it from a draw with yearly effects and extra variation; compared by age group "
        "and on whether the 95% band holds the truth. Closed-form truth recovery, not mgcv parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="scripts/gam_dashboard_year_effect.py closed form",
            right_producer="each formula on a draw, through the dashboard's functions",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage")
    ),
)

# --- the measurement ----------------------------------------------------------------------------

type Case = tuple[str, str, str, int]
type Scores = dict[tuple[str, str], tuple[float, float, float]]


def draw(series: str, effect: str, truth: str, seed: int) -> pl.DataFrame:
    s = SERIES[series]
    years = np.arange(s.first, s.last + 1)
    rng = np.random.default_rng(seed)
    kind, size, _truths = EFFECTS[effect]
    shocks = size * yearly_effects(kind, rng, years.size)
    trend = np.pad(np.cumsum(underlying(truth, years), axis=1), ((0, 0), (1, 0)))
    q_base = 0.004 * np.exp(0.08 * (AGES - 45.0))
    # Lives thin out with age, as in a population: half are left at 75 and 8% at 90.
    lives = 1.0 / (1.0 + np.exp(-(75.0 - AGES) / 6.0))
    lives *= s.deaths_a_year / float((lives * q_base).sum())
    mean = ((lives * q_base)[:, None] * np.exp(shocks - trend)).ravel()
    deaths = rng.negative_binomial(mean / (s.variation - 1.0), 1.0 / s.variation).astype(np.float64)
    exposure = np.repeat(lives, years.size)
    names = ("central_exposure", "death_count")
    if s.amount:
        names, exposure = ("amount_exposed", "death_amount"), 1.0e5 * exposure
        square = 1.5**2
        some = deaths > 0
        deaths[some] = rng.gamma(deaths[some] / square, 1.0e5 * square)
    return pl.DataFrame(
        {
            "attained_age": np.repeat(AGES, years.size).astype(np.int64),
            "calendar_year": np.tile(years, AGES.size),
            names[0]: exposure,
            names[1]: deaths,
            "q_base": np.repeat(q_base, years.size),
        }
    )


def formula(model: str, amount: bool) -> str:
    deaths, offset = (
        ("death_amount", "log_expected_amount") if amount else ("death_count", "log_expected")
    )
    return (
        f'{deaths} ~ s(attained_age, bs="cr", k=8) + s(calendar_year, bs="cr", k=5) '
        f'+ ti(attained_age, calendar_year, bs="cr") + {TERMS[model]}offset({offset})'
    )


def score(run: GamRunResult, data: pl.DataFrame, truth: np.ndarray, basis: str) -> Scores | None:
    """Mean squared error, coverage of the 95% band and mean half-width, by age group, on the log
    scale, where the band is symmetric. The share of cells that the page masks is under "masked".
    None for a fit that failed or did not converge."""
    if run.fit is None or not run.fit.converged:
        return None
    s = improvement_surface(run.fit, data)
    change, low, high = (np.log1p(-x) for x in (s.mi, s.mi_upper, s.mi_lower))
    parts = ((change - truth) ** 2, (low <= truth) & (truth <= high), 0.5 * (high - low))
    masked = float(mask_surface(s, data, basis=basis).masked.mean())
    out: Scores = {("all", "masked"): (masked, 0.0, 0.0)}
    for group, rows in GROUPS.items():
        for quantity, years in (("single years", slice(None)), ("last year", slice(-1, None))):
            mse, cover, half = (float(p[rows, years].mean()) for p in parts)
            out[group, quantity] = (mse, cover, half)
    return out


def measure(case: Case) -> dict[tuple[str, str], tuple[Scores | None, float]]:
    """Every engine and formula on one draw, with the seconds of the fit alone."""
    series, _effect, truth, _seed = case
    warnings.simplefilter("ignore")
    s = SERIES[series]
    basis = "amount" if s.amount else "count"
    data = prepare_frame(draw(*case), basis)
    true = -underlying(truth, np.arange(s.first, s.last + 1))

    def scored(model: str, family: str, engine: str) -> tuple[Scores | None, float]:
        run = run_gam_request(data, formula(model, s.amount), family, engine)  # type: ignore[arg-type]
        try:
            return score(run, data, true, basis), run.seconds
        except (PolarisComputationError, PolarisValidationError):
            return None, run.seconds

    family = "quasipoisson"
    out = {}
    if not s.amount:
        start = run_gam_request(data, formula(TODAY, False), "poisson", "gam")
        if start.fit is not None and start.fit.dispersion.pearson <= NOTABLE_VARIATION:
            family = "poisson"
    for engine, model in itertools.product(ENGINES, TERMS):
        out[engine, model] = scored(model, family, engine)
    if series == "8 years, large":
        for model in TERMS:
            out["gam, poisson kept", model] = scored(model, "poisson", "gam")
    return out


type Key = tuple[str, str, str, str, str, str]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    parser.add_argument("--first-seed", type=int, default=SEEDS[0])
    parser.add_argument("--seeds", type=int, default=len(SEEDS), help="Fewer, to try the script.")
    args = parser.parse_args()
    seeds = range(args.first_seed, args.first_seed + args.seeds)
    cases: list[Case] = [
        (s, e, t, seed) for s in SERIES for e, v in EFFECTS.items() for t in v[2] for seed in seeds
    ]
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    results = {}
    with ProcessPoolExecutor(args.workers, multiprocessing.get_context("spawn")) as pool:
        for case, out in zip(cases, pool.map(measure, cases, chunksize=4), strict=True):
            results[case] = out
            if len(results) % 200 == 0:
                print(f"{len(results)} of {len(cases)} draws", file=sys.stderr, flush=True)

    by_draw: dict[Key, np.ndarray] = {}
    error: dict[Key, float] = {}
    cover: dict[Key, float] = {}
    half: dict[Key, float] = {}
    masked: dict[tuple[str, str, str, str], float] = {}
    failed: dict[tuple[str, str], int] = {}
    seconds: dict[tuple[str, str, str], list[float]] = {}
    kept = "gam, poisson kept"
    for series, effect in itertools.product(SERIES, EFFECTS):
        draws = [results[series, effect, t, s] for t in EFFECTS[effect][2] for s in seeds]
        for engine in (*ENGINES, kept):
            if (engine, TODAY) not in draws[0]:
                continue
            fits = {m: [d[engine, m] for d in draws] for m in TERMS}
            # Compared where every formula fitted, so that a hard draw counts for all or none.
            ok = [i for i in range(len(draws)) if all(fits[m][i][0] is not None for m in TERMS)]
            for model in TERMS:
                failed[engine, model] = failed.get((engine, model), 0) + sum(
                    a[0] is None and b[0] is not None
                    for a, b in zip(fits[model], fits[TODAY], strict=True)
                )
                seconds.setdefault((engine, series, model), []).extend(x[1] for x in fits[model])
                scores = [fits[model][i][0] for i in ok]
                masked[engine, series, effect, model] = float(
                    np.mean([x["all", "masked"][0] for x in scores if x is not None])
                )
                for group, quantity in itertools.product(GROUPS, QUANTITIES):
                    key = (engine, series, effect, model, group, quantity)
                    by_draw[key] = np.array([x[group, quantity] for x in scores if x is not None])
                    mse, cover[key], half[key] = (float(x) for x in by_draw[key].mean(axis=0))
                    error[key] = 100.0 * mse**0.5

    print(evidence_headline(CLAIM))
    print(
        f"\nError (RMS) in percentage points of annual improvement / coverage of the 95% band / "
        f"its half-width. {2 * len(seeds)} draws a row, {len(seeds)} for a sudden change."
    )
    heads = [f"{q}, {g}" for q in QUANTITIES for g in GROUPS]
    for engine in (*ENGINES, kept):
        print(f"\n{engine}:\n")
        print("| series | yearly effect | formula | " + " | ".join(heads) + " | masked |")
        print("|---" * (4 + len(heads)) + "|")
        for series, effect, model in itertools.product(SERIES, EFFECTS, TERMS):
            if (engine, series, effect, model) not in masked:
                continue
            row = " | ".join(
                f"{error[k]:.2f} / {cover[k]:.2f} / {100 * half[k]:.2f}"
                for k in ((engine, series, effect, model, g, q) for q in QUANTITIES for g in GROUPS)
            )
            share = f"{masked[engine, series, effect, model]:.1%}"
            print(f"| {series} | {effect} | {model} | {row} | {share} |")

    print("\nMedian seconds of the fit alone (longest in brackets):\n")
    for engine, series in itertools.product(ENGINES, SERIES):
        times = {m: seconds[engine, series, m] for m in TERMS}
        print(
            f"- {engine}, {series}: "
            + ", ".join(f"{m} {np.median(t):.2f} ({max(t):.2f})" for m, t in times.items())
        )

    def benefit(new: str, old: str) -> bool:
        cells = list(itertools.product(ENGINES, MAIN, HIT, GROUPS, QUANTITIES))
        pairs = [((e, s, f, new, g, q), (e, s, f, old, g, q)) for e, s, f, g, q in cells]
        ratio = float(np.exp(np.mean([np.log(error[a] / error[b]) for a, b in pairs])))
        gain = float(np.mean([cover[a] - cover[b] for a, b in pairs]))
        met = ratio <= 0.9 and gain >= 0.05
        print(
            f"\nRule 1, {new} against {old}: {'met' if met else 'not met'}. Error {ratio:.2f} "
            f"times, coverage {100 * gain:+.1f} points."
        )
        return met

    def harmless(new: str, old: str) -> bool:
        cells = list(itertools.product(ENGINES, SERIES, EFFECTS, GROUPS, QUANTITIES))
        worse, much = [], 0
        for e, s, f, g, q in cells:
            a, b = (e, s, f, new, g, q), (e, s, f, old, g, q)
            gap = by_draw[a] - by_draw[b]
            sure = np.abs(gap.mean(axis=0)) > 2.0 * gap.std(axis=0, ddof=1) / len(gap) ** 0.5
            rise, loss = error[a] - error[b], cover[b] - cover[a]
            ratio = error[a] / error[b]
            if sure[0] and rise > MAX_RISE and ratio > MAX_RATIO:
                worse.append(f"{e}, {s}, {f}, {q} at {g}: error {error[a]:.2f} for {error[b]:.2f}")
                much += ratio > MUCH_RATIO
            if sure[1] and cover[a] < MIN_COVERAGE and loss > MAX_LOSS:
                worse.append(
                    f"{e}, {s}, {f}, {q} at {g}: covered {cover[a]:.2f} for {cover[b]:.2f}"
                )
                much += loss > MUCH_LOSS
        fails = sum(failed[e, new] - failed[e, old] for e in ENGINES)
        met = len(worse) <= MAX_SHARE_WORSE * len(cells) and not much and fails <= 0
        print(
            f"\nRule 2, {new} against {old}: {'met' if met else 'broken'}. Worse {len(worse)} "
            f"times in {len(cells)} cells, much worse {much}, more failed fits {fails}."
        )
        for line in worse:
            print(f"- {line}")
        return met

    good = {}
    for new in (EQUAL, SLOPE):
        first = benefit(new, TODAY)
        good[new] = harmless(new, TODAY) and first
    benefit(SLOPE, EQUAL)
    choice = EQUAL if good[EQUAL] else TODAY
    slope_holds = harmless(SLOPE, EQUAL)
    if good[SLOPE] and (slope_holds or not good[EQUAL]):
        choice = SLOPE
    print(f"\nRule 3: {choice}.")


if __name__ == "__main__":
    main()
