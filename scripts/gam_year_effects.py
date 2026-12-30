"""Are good and bad years taken for a trend, and does a random effect for year help (ADR-278)?

    uv run python scripts/gam_year_effects.py            # about 25 minutes on four cores

In a bad year, such as one with a severe flu season, deaths rise at all ages at once. That is not a
change in the underlying rate, but a smooth in calendar year may follow it. Here the underlying
improvement is known, and every year gets its own effect on the deaths of all ages. Two models are
fitted to the same draws: ``fit_improvement`` as it was then shipped, which is now
``year_effect=False``, and the same with a random effect for the year, ``s(year_effect, bs="re")``,
which the improvement leaves out and which is now the default. Both are compared with the
underlying improvement, not with the realised change from one year to the next: a projection starts
from the first. Closed-form truth, not ``mgcv`` parity. Prints Markdown. The settings, seeds, bounds
and rules below were committed before the first run. A miss is a result.
"""

import argparse
import dataclasses
import itertools
import multiprocessing
import os
import warnings
from concurrent.futures import ProcessPoolExecutor
from statistics import NormalDist
from typing import Final

import numpy as np
import polars as pl

from polaris_re.analytics.experience_diligence import default_windows
from polaris_re.analytics.experience_hgam import ImprovementFit, _fit, fit_improvement
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)

# --- fixed before the first run -----------------------------------------------------------------

SEEDS: Final = tuple(20267000 + i for i in range(40))
"""Not used by an earlier study."""

AGES: Final = np.arange(40, 91)
SERIES: Final[dict[str, tuple[int, int, float]]] = {
    "30 years, large": (1990, 2019, 3.0e5),
    "8 years, large": (2012, 2019, 3.0e5),
    "8 years, small": (2012, 2019, 6.0e3),
}
"""First and last year, and lives at each age. "Large" gives about 500,000 deaths a year, as in
GBRTENW (505,000) and ILEC (544,000); "small" a fiftieth, as one company might have."""

EFFECTS: Final[dict[str, tuple[float, float]]] = {
    "none": (0.0, 0.0),
    "0.5%": (0.005, 0.0),
    "1%": (0.01, 0.0),
    "2%": (0.02, 0.0),
    "1%, persistent": (0.01, 0.5),
}
"""Standard deviation of the yearly effect on log deaths, and its correlation from year to year.

1% is what the committed ILEC reports show: their standardised A/E by year strays 0.94% to 1.17%
(standard deviation) from a straight line or a parabola, where chance in 540,000 deaths gives 0.14%.
The HMD reports carry no series by year. There the shipped model and the older one differ by 0.39
and 0.57 points in single years, which effects of about 0.5% or more would give. So 0.5% and 2%
bracket it. The persistent case breaks the model's assumption that years are independent. It has no
bound.
"""

VARIATION: Final = 2.0
"""Variance over mean within a cell, on top of the yearly effect. ILEC's report has 2.3."""

STARTS: Final = (1, 3, 5)
"""A projection's starting rate: the average annual improvement over this many last years. The
shipped one is 1 (ADR-276)."""

MIN_COVERAGE: Final = 0.85
"""ADR-275's bound for data with extra variation. A row pools the three truths, 120 draws."""
MAX_RMSE_RATIO: Final = 1.10

SHIPPED: Final = "as shipped"
CANDIDATE: Final = "year effect"

# Rules.
# 1. The reading "single years are taken for trend" holds if, on both large series, the shipped
#    model's band for single years covers at least 85% without yearly effects and less at 1%.
# 2. The candidate's bounds, in each row without persistence: no failed fit; coverage at least 85%
#    for single years, for the last year and for the change over a window; errors at most 1.10
#    times the shipped model's, in all three.
# 3. The candidate is recommended if it misses no bound, or if every bound it misses is missed by
#    more in the shipped model.
# 4. A longer start is recommended for a model if, over the rows without persistence, its worst
#    error relative to the best start of that row is lower than the last year's by more than 10%,
#    and its coverage is at least 85% wherever the last year's is.


def _logistic(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def underlying(truth: str, years: np.ndarray) -> np.ndarray:
    """``-log(1 - MI)`` on ``AGES`` by ``years[1:]``."""
    age, year = np.meshgrid(AGES.astype(np.float64), years[1:].astype(np.float64), indexing="ij")
    middle = 0.5 * float(years[0] + years[-1])
    if truth == "flat":
        return np.full(age.shape, 0.015, dtype=np.float64)
    if truth == "sharp in age":
        return 0.01 + 0.02 * _logistic((age - 65.0) / 2.0)
    return 0.025 - 0.020 * _logistic(year - middle)


TRUTHS: Final = ("flat", "sharp in age", "slowdown halfway")

CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes the underlying improvement from a closed form; each model computes "
        "it from a draw with yearly effects and extra variation; compared at every age and on "
        "whether the 95% band holds the truth. Closed-form truth recovery, not mgcv parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="scripts/gam_year_effects.py closed form",
            right_producer="each model on a draw",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage")
    ),
)

# --- the measurement ----------------------------------------------------------------------------

type Case = tuple[str, str, str, int]


def draw(series: str, effect: str, truth: str, seed: int) -> pl.DataFrame:
    first, last, lives = SERIES[series]
    years = np.arange(first, last + 1)
    rng = np.random.default_rng(seed)
    size, persistence = EFFECTS[effect]
    shocks = rng.standard_normal(years.size)
    for i in range(1, years.size):
        shocks[i] = persistence * shocks[i - 1] + (1.0 - persistence**2) ** 0.5 * shocks[i]
    trend = np.pad(np.cumsum(underlying(truth, years), axis=1), ((0, 0), (1, 0)))
    age = np.repeat(AGES.astype(np.float64), years.size)
    q_base = 0.004 * np.exp(0.08 * (age - 45.0))
    mean = lives * q_base * np.exp((size * shocks - trend).ravel())
    deaths = rng.negative_binomial(mean / (VARIATION - 1.0), 1.0 / VARIATION)
    return pl.DataFrame(
        {
            "attained_age": age.astype(np.int64),
            "calendar_year": np.tile(years, AGES.size),
            "central_exposure": np.full(age.shape, lives, dtype=np.float64),
            "death_count": deaths.astype(np.float64),
            "q_base": q_base,
        }
    )


def with_year_effect(shipped: ImprovementFit) -> ImprovementFit:
    """The same model with a random effect for the year. It is the same in both years of a
    contrast, so it drops out of the improvement."""
    frame = shipped.frame.with_columns(
        year_effect=pl.col("calendar_year").cast(pl.Int64).cast(pl.String)
    )
    formula = shipped.formula.replace(" + offset(", ' + s(year_effect, bs="re") + offset(')
    fit, scaled = _fit(formula, frame, "count", None)
    return dataclasses.replace(
        shipped, fit=fit, frame=frame, formula=formula, overdispersion_applied=scaled
    )


def _window(fit: ImprovementFit, start: int, end: int) -> tuple[np.ndarray, np.ndarray]:
    """Annual log change over a window and its standard error, by age."""
    s = fit.improvement_between(start, end, AGES)
    width = 2.0 * NormalDist().inv_cdf(0.975) * (end - start)
    change = np.log1p(-s.mi_grid[:, 0]) / (end - start)
    return change, (np.log1p(-s.mi_lower[:, 0]) - np.log1p(-s.mi_upper[:, 0])) / width


def _score(estimate: np.ndarray, se: np.ndarray, truth: np.ndarray) -> tuple[float, float, float]:
    """Mean squared error, coverage of the 95% band and mean half-width."""
    z = NormalDist().inv_cdf(0.975)
    inside = np.abs(estimate - truth) <= z * se
    return float(np.mean((estimate - truth) ** 2)), float(np.mean(inside)), float(np.mean(z * se))


def measure(case: Case) -> dict[str, dict[str, tuple[float, float, float]] | None]:
    """Both models on one draw, on the log scale, where the band is symmetric."""
    series, _effect, truth, _ = case
    warnings.simplefilter("ignore")
    first, last, _lives = SERIES[series]
    years = np.arange(first, last + 1)
    log_change = -underlying(truth, years)
    windows = default_windows(first, last)
    assert windows is not None
    cells = draw(*case)
    out: dict[str, dict[str, tuple[float, float, float]] | None] = {}
    try:
        shipped = fit_improvement(cells, year_effect=False)
    except PolarisComputationError:
        return {SHIPPED: None, CANDIDATE: None}
    for name in (SHIPPED, CANDIDATE):
        try:
            fit = shipped if name == SHIPPED else with_year_effect(shipped)
        except PolarisComputationError:
            out[name] = None
            continue
        s = fit.improvement_surface(ages=AGES)
        z = NormalDist().inv_cdf(0.975)
        se = (np.log1p(-s.mi_lower) - np.log1p(-s.mi_upper)) / (2.0 * z)
        scores = {"single years": _score(np.log1p(-s.mi_grid), se, log_change)}
        for n in STARTS:
            scores[f"start {n}"] = _score(*_window(fit, last - n, last), log_change[:, -1])
        parts = []
        for start, end in windows:
            true = log_change[:, start - first : end - first].mean(axis=1)
            parts.append(_score(*_window(fit, start, end), true))
        scores["window"] = tuple(np.mean(parts, axis=0))  # type: ignore[assignment]
        use = {t.label: t for t in fit.smooth_use()}["s(calendar_year)"]
        scores["year smooth"] = (use.edf, float(use.n_coef), 0.0)
        out[name] = scores
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    args = parser.parse_args()
    cases: list[Case] = list(itertools.product(SERIES, EFFECTS, TRUTHS, SEEDS))
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    with ProcessPoolExecutor(args.workers, multiprocessing.get_context("spawn")) as pool:
        results = dict(zip(cases, pool.map(measure, cases, chunksize=2), strict=True))

    quantities = ("single years", "window", *(f"start {n}" for n in STARTS))
    print(evidence_headline(CLAIM))

    def pooled(
        series: str, effect: str, model: str, truths: tuple[str, ...]
    ) -> tuple[dict[str, tuple[float, float, float]], int]:
        draws = [results[series, effect, t, s][model] for t in truths for s in SEEDS]
        ok = [d for d in draws if d is not None]
        table = {}
        for q in (*quantities, "year smooth"):
            mse, coverage, half = np.mean([d[q] for d in ok], axis=0)
            table[q] = (float(mse), float(coverage), float(half))
        return table, len(draws) - len(ok)

    print(
        f"\n{len(SEEDS) * len(TRUTHS)} draws a row, over the three truths. Error (RMS) and band "
        "half-width in percentage points of annual improvement; coverage of the 95% band. "
        '"Start n" is the average of the last n years, against the truth of the last year.\n'
    )
    print("| series | yearly effect | model | " + " | ".join(quantities) + " | year smooth |")
    print("|---" * (len(quantities) + 4) + "|")
    for series, effect in itertools.product(SERIES, EFFECTS):
        for model in (SHIPPED, CANDIDATE):
            table, failed = pooled(series, effect, model, TRUTHS)
            cells = [
                f"{100 * table[q][0] ** 0.5:.2f} / {table[q][1]:.2f} / {100 * table[q][2]:.2f}"
                for q in quantities
            ]
            use = f"{table['year smooth'][0]:.1f} of {table['year smooth'][1]:.0f}"
            note = f" ({failed} failed)" if failed else ""
            print(f"| {series} | {effect} | {model}{note} | " + " | ".join(cells) + f" | {use} |")

    print("\nBounds the candidate misses, and the shipped model's coverage below the same bound:\n")
    for series, effect in itertools.product(SERIES, EFFECTS):
        if EFFECTS[effect][1]:
            continue
        old, _ = pooled(series, effect, SHIPPED, TRUTHS)
        new, failed = pooled(series, effect, CANDIDATE, TRUTHS)
        missed = [f"{failed} failed"] if failed else []
        for q in ("single years", "start 1", "window"):
            ratio = (new[q][0] / old[q][0]) ** 0.5
            if new[q][1] < MIN_COVERAGE:
                missed.append(f"{q} coverage {new[q][1]:.2f}")
            if ratio > MAX_RMSE_RATIO:
                missed.append(f"{q} error {ratio:.2f} times")
        low = [
            f"{q} {old[q][1]:.2f}"
            for q in ("single years", "start 1", "window")
            if old[q][1] < MIN_COVERAGE
        ]
        print(
            f"- {series}, {effect}: candidate {', '.join(missed) or 'none'}; "
            f"shipped {', '.join(low) or 'none'}"
        )

    print("\nWorst error of each start, relative to the best start of the same row:\n")
    for model in (SHIPPED, CANDIDATE):
        worst = dict.fromkeys(STARTS, 0.0)
        for series, effect in itertools.product(SERIES, EFFECTS):
            if EFFECTS[effect][1]:
                continue
            table, _ = pooled(series, effect, model, TRUTHS)
            errors = {n: table[f"start {n}"][0] ** 0.5 for n in STARTS}
            for n in STARTS:
                worst[n] = max(worst[n], errors[n] / min(errors.values()))
        print(f"- {model}: " + ", ".join(f"{n} years {r:.2f}" for n, r in worst.items()))

    print("\nBy truth, for the last year (error / coverage):\n")
    print(
        "| series | yearly effect | truth | "
        + " | ".join(f"{m}, start {n}" for m in (SHIPPED, CANDIDATE) for n in STARTS)
        + " |"
    )
    print("|---" * (3 + 2 * len(STARTS)) + "|")
    for series, effect, truth in itertools.product(SERIES, EFFECTS, TRUTHS):
        row = []
        for model in (SHIPPED, CANDIDATE):
            table, _ = pooled(series, effect, model, (truth,))
            row += [
                f"{100 * table[f'start {n}'][0] ** 0.5:.2f} / {table[f'start {n}'][1]:.2f}"
                for n in STARTS
            ]
        print(f"| {series} | {effect} | {truth} | " + " | ".join(row) + " |")


if __name__ == "__main__":
    main()
