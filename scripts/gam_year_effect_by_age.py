"""Does a good or bad year need an effect that varies by age (ADR-279)?

    uv run python scripts/gam_year_effect_by_age.py     # about 90 minutes on four cores

``fit_improvement`` gives each calendar year one effect on the deaths of all ages (ADR-278). Real
bad years hit older ages harder: on HMD, a rough regression put the effect at 0.4 to 0.7 of the
fitted one below age 70 and 1.2 to 1.4 at 80 to 89. Here the underlying improvement is known, and
years are good or bad equally at all ages, more at older ages, or differently for young and old.
Three models are fitted to the same draws:

- the default, ``s(year_effect, bs="re")``;
- *slope*, the same with a second random effect for each year that grows in a straight line with
  age, ``s(year_effect, bs="re", by=age_slope)``;
- *curve*, a random smooth curve in age for each year instead,
  ``s(attained_age, year_effect, bs="fs", k=4)``.

The improvement leaves every one of these terms out, as they are the same at both ends of a
contrast. It is scored by age group against the underlying improvement. Closed-form truth, not
``mgcv`` parity. Prints Markdown. The settings, seeds, bounds and rules below were committed before
the first run. A miss is a result. Before that, a pilot on 4 other seeds, at other settings, served
to pick these two forms (a third, a shared effect and a curve together, was too slow), and this
script ran once on seeds 1 and 2 to see that it works. Neither changed a bound or a rule.
"""

import argparse
import dataclasses
import itertools
import multiprocessing
import os
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from typing import Final

import numpy as np
import polars as pl

from polaris_re.analytics.experience_diligence import default_windows
from polaris_re.analytics.experience_hgam import ImprovementFit, fit_improvement
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)
from polaris_re.gam.hgam_adapter import gam

# --- fixed before the first run -----------------------------------------------------------------

SEEDS: Final = tuple(20268000 + i for i in range(40))
"""Not used by an earlier study."""

AGES: Final = np.arange(40, 91)
GROUPS: Final[dict[str, slice]] = {
    "40-69": slice(0, 30),
    "70-79": slice(30, 40),
    "80-90": slice(40, 51),
}
SERIES: Final[dict[str, tuple[int, int, float, float]]] = {
    "30 years, large": (1990, 2019, 5.0e5, 5.0),
    "8 years, large": (2012, 2019, 5.0e5, 2.0),
    "8 years, small": (2012, 2019, 1.0e4, 2.0),
}
"""First and last year, deaths a year, and the variance over mean within a cell. The first is like
HMD, whose dispersion is 4 and 16, and the others like ILEC, whose committed report has 2.3."""

EFFECTS: Final[dict[str, tuple[str, float]]] = {
    "none": ("equal", 0.0),
    "equal, 1%": ("equal", 0.01),
    "older, 1%": ("older", 0.01),
    "older, 2%": ("older", 0.02),
    "separate, 1%": ("separate", 0.01),
}
"""How a year's effect varies by age, and the standard deviation of its size on log deaths.
"Older" is 0.5 times the size at 45, 0.95 at 75 and 1.3 at 85, close to the two HMD populations on
average, and follows a curve that neither candidate can match exactly. "Separate" gives young and
old an effect each, independent, which cross over at 75."""

MIN_COVERAGE: Final = 0.85
"""ADR-275's and ADR-278's bound. A row pools the two truths, 80 draws."""
MAX_RMSE_RATIO: Final = 1.10
"""Against the default's error in the same row."""

DEFAULT: Final = "default"
SLOPE: Final = "slope"
CURVE: Final = "curve"
QUANTITIES: Final = ("single years", "last year", "window")
"""Every year's improvement, the last year's, which a projection starts from (ADR-276), and the
average over each of the diligence harness's windows."""

# Rules. A cell is a series, an effect, an age group and a quantity.
# 1. The default "fails older ages" if its coverage is below 85% at 80-90 on "older, 1%", for
#    single years or the last year, on the 30-year series.
# 2. A candidate's bounds, in every cell: coverage at least 85%, and an error at most 1.10 times
#    the default's. And no failed fit.
# 3. A candidate is recommended over the default if it has no failed fit, misses no bound on error,
#    has nowhere a coverage below 85% that is also more than 3 points below the default's, and on
#    "older, 1%" at 80-90, on 30 years, for single years or the last year, either raises coverage by
#    at least 5 points or lowers the error by at least 10%.
# 4. If both are recommended, slope, the simpler and faster one, unless curve's error at 80-90,
#    averaged over the older and separate effects, all series and single and last years, is more
#    than 10% lower.


def _logistic(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


TRUTHS: Final = ("sharp in age", "slowdown halfway")


def underlying(truth: str, years: np.ndarray) -> np.ndarray:
    """``-log(1 - MI)`` on ``AGES`` by ``years[1:]``. Two of the truths of ADR-278."""
    age, year = np.meshgrid(AGES.astype(np.float64), years[1:].astype(np.float64), indexing="ij")
    if truth == "sharp in age":
        return 0.01 + 0.02 * _logistic((age - 65.0) / 2.0)
    return 0.025 - 0.020 * _logistic(year - 0.5 * float(years[0] + years[-1]))


CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes the underlying improvement from a closed form; each model computes "
        "it from a draw with yearly effects and extra variation; compared by age group and on "
        "whether the 95% band holds the truth. Closed-form truth recovery, not mgcv parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="scripts/gam_year_effect_by_age.py closed form",
            right_producer="each model on a draw",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage")
    ),
)

# --- the measurement ----------------------------------------------------------------------------

type Case = tuple[str, str, str, int]
type Scores = dict[tuple[str, str], tuple[float, float, float]]


def yearly_effects(kind: str, rng: np.random.Generator, n_years: int) -> np.ndarray:
    """On ``AGES`` by year, for a size of 1."""
    old, young = rng.standard_normal((2, n_years))
    rise = _logistic((AGES - 75.0) / 5.0)
    if kind == "equal":
        return np.tile(old, (AGES.size, 1))
    if kind == "older":
        return np.outer(0.5 + 0.9 * rise, old)
    return np.outer(rise, old) + np.outer(1.0 - rise, young)


def draw(series: str, effect: str, truth: str, seed: int) -> pl.DataFrame:
    first, last, deaths_a_year, variation = SERIES[series]
    years = np.arange(first, last + 1)
    rng = np.random.default_rng(seed)
    kind, size = EFFECTS[effect]
    shocks = size * yearly_effects(kind, rng, years.size)
    trend = np.pad(np.cumsum(underlying(truth, years), axis=1), ((0, 0), (1, 0)))
    q_base = 0.004 * np.exp(0.08 * (AGES - 45.0))
    # Lives thin out with age, as in a population: half are left at 75 and 8% at 90.
    lives = _logistic((75.0 - AGES) / 6.0)
    lives *= deaths_a_year / float((lives * q_base).sum())
    mean = ((lives * q_base)[:, None] * np.exp(shocks - trend)).ravel()
    deaths = rng.negative_binomial(mean / (variation - 1.0), 1.0 / variation)
    return pl.DataFrame(
        {
            "attained_age": np.repeat(AGES, years.size).astype(np.int64),
            "calendar_year": np.tile(years, AGES.size),
            "central_exposure": np.repeat(lives, years.size),
            "death_count": deaths.astype(np.float64),
            "q_base": np.repeat(q_base, years.size),
        }
    )


def by_age(default: ImprovementFit, cells: pl.DataFrame, model: str) -> ImprovementFit:
    """The default's model with another year effect, at the default's family."""
    shared = 's(year_effect, bs="re")'
    term = {
        SLOPE: f'{shared} + s(year_effect, bs="re", by=age_slope)',
        CURVE: 's(attained_age, year_effect, bs="fs", k=4, xt="cr")',
    }[model]
    # Centred where the deaths are, so that the two effects of a year are close to independent.
    age, deaths = cells["attained_age"], cells["death_count"]
    centre = float((age * deaths).sum()) / float(deaths.sum())
    frame = default.frame.with_columns(age_slope=(age.cast(pl.Float64) - centre) / 10.0)
    formula = default.formula.replace(shared, term)
    family = "quasipoisson" if default.overdispersion_applied else "poisson"
    fit = gam(formula, frame, family=family)
    if not fit.converged:
        raise PolarisComputationError("The model did not converge.")
    return dataclasses.replace(default, fit=fit, frame=frame, formula=formula)


def score(
    fit: ImprovementFit,
    truth: np.ndarray,
    first: int,
    last: int,
    groups: dict[str, slice] = GROUPS,
) -> Scores:
    """Mean squared error, coverage of the 95% band and mean half-width, by age group. On the log
    scale, where the band is symmetric."""

    def compare(
        mi: np.ndarray, lower: np.ndarray, upper: np.ndarray, true: np.ndarray, n: int
    ) -> tuple[np.ndarray, ...]:
        change, low, high = (np.log1p(-x) / n for x in (mi, upper, lower))
        inside = (low <= true) & (true <= high)
        return (change - true) ** 2, inside, 0.5 * (high - low)

    s = fit.improvement_surface(ages=AGES)
    single = compare(s.mi_grid, s.mi_lower, s.mi_upper, truth, 1)
    parts = {"single years": single, "last year": tuple(x[:, -1:] for x in single)}
    windows = default_windows(first, last)
    assert windows is not None
    over = []
    for start, end in windows:
        w = fit.improvement_between(start, end, AGES)
        true = truth[:, start - first : end - first].mean(axis=1, keepdims=True)
        over.append(compare(w.mi_grid, w.mi_lower, w.mi_upper, true, end - start))
    parts["window"] = tuple(np.hstack(x) for x in zip(*over, strict=True))
    return {
        (group, quantity): tuple(float(x[rows].mean()) for x in parts[quantity])  # type: ignore[misc]
        for group, rows in groups.items()
        for quantity in QUANTITIES
    }


def measure(case: Case) -> dict[str, tuple[Scores, float] | None]:
    """Every model on one draw, with its seconds. None is a failed fit."""
    series, _effect, truth, _seed = case
    warnings.simplefilter("ignore")
    first, last = SERIES[series][:2]
    cells = draw(*case)
    true = -underlying(truth, np.arange(first, last + 1))
    out: dict[str, tuple[Scores, float] | None] = dict.fromkeys((DEFAULT, SLOPE, CURVE))
    try:
        clock = time.perf_counter()
        # Since ADR-279 *slope* is what the product fits without this argument.
        default = fit_improvement(cells, year_effect_by_age=False)
        out[DEFAULT] = (score(default, true, first, last), time.perf_counter() - clock)
    except PolarisComputationError:
        return out
    for model in (SLOPE, CURVE):
        clock = time.perf_counter()
        try:
            fit = by_age(default, cells, model)
        except PolarisComputationError:
            continue
        out[model] = (score(fit, true, first, last), time.perf_counter() - clock)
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

    models = (DEFAULT, SLOPE, CURVE)
    error: dict[tuple[str, str, str, str, str], float] = {}
    cover: dict[tuple[str, str, str, str, str], float] = {}
    half: dict[tuple[str, str, str, str, str], float] = {}
    failed: dict[tuple[str, str, str], int] = {}
    seconds: dict[tuple[str, str], list[float]] = {}
    for series, effect, model in itertools.product(SERIES, EFFECTS, models):
        draws = [results[series, effect, t, s][model] for t in TRUTHS for s in SEEDS]
        ok = [d for d in draws if d is not None]
        failed[series, effect, model] = len(draws) - len(ok)
        seconds.setdefault((series, model), []).extend(d[1] for d in ok)
        for group, quantity in itertools.product(GROUPS, QUANTITIES):
            key = (series, effect, model, group, quantity)
            mse, cover[key], half[key] = np.mean([d[0][group, quantity] for d in ok], axis=0)
            error[key] = 100.0 * float(mse) ** 0.5

    print(evidence_headline(CLAIM))
    print(
        f"\n{len(SEEDS) * len(TRUTHS)} draws a row, over the two truths. Error (RMS) in percentage "
        "points of annual improvement / coverage of the 95% band / its half-width.\n"
    )
    heads = [f"{q}, {g}" for q in QUANTITIES for g in GROUPS]
    print("| series | yearly effect | model | " + " | ".join(heads) + " |")
    print("|---" * (3 + len(heads)) + "|")
    for series, effect, model in itertools.product(SERIES, EFFECTS, models):
        row = [
            f"{error[k]:.2f} / {cover[k]:.2f} / {100 * half[k]:.2f}"
            for k in ((series, effect, model, g, q) for q in QUANTITIES for g in GROUPS)
        ]
        note = f" ({failed[series, effect, model]} failed)" * bool(failed[series, effect, model])
        print(f"| {series} | {effect} | {model}{note} | " + " | ".join(row) + " |")

    print("\nMedian seconds a fit, with its scoring:\n")
    for series in SERIES:
        print(
            f"- {series}: " + ", ".join(f"{m} {np.median(seconds[series, m]):.1f}" for m in models)
        )

    older = ("30 years, large", "older, 1%")
    low = {q: cover[(*older, DEFAULT, "80-90", q)] for q in QUANTITIES[:2]}
    print(
        f"\nRule 1: the default {'fails' if min(low.values()) < MIN_COVERAGE else 'holds at'} "
        "older ages. Coverage: " + ", ".join(f"{q} {c:.2f}" for q, c in low.items()) + "."
    )
    recommended = []
    for model in (SLOPE, CURVE):
        print(f"\nBounds that {model} misses, with the default's coverage in brackets:\n")
        errors, worse = 0, 0
        for series, effect in itertools.product(SERIES, EFFECTS):
            missed = []
            for group, q in itertools.product(GROUPS, QUANTITIES):
                new, old = (series, effect, model, group, q), (series, effect, DEFAULT, group, q)
                if cover[new] < MIN_COVERAGE:
                    missed.append(f"{q} at {group} covered {cover[new]:.2f} ({cover[old]:.2f})")
                    worse += cover[new] < cover[old] - 0.03
                if error[new] > MAX_RMSE_RATIO * error[old]:
                    missed.append(f"{q} at {group} error {error[new] / error[old]:.2f} times")
                    errors += 1
            if missed:
                print(f"- {series}, {effect}: " + "; ".join(missed))
        gains = any(
            cover[(*older, model, "80-90", q)] - low[q] >= 0.05
            or error[(*older, model, "80-90", q)] <= 0.9 * error[(*older, DEFAULT, "80-90", q)]
            for q in QUANTITIES[:2]
        )
        fails = sum(failed[s, e, model] for s, e in itertools.product(SERIES, EFFECTS))
        good = gains and not (fails or errors or worse)
        recommended += [model] * good
        print(
            f"\nRule 3: {model} is {'' if good else 'not '}recommended. Failed fits {fails}, error "
            f"bounds missed {errors}, coverage below 85% and over 3 points under the default's "
            f"{worse}, gain at older ages {'yes' if gains else 'no'}."
        )
    means = {
        m: np.mean(
            [
                error[s, e, m, "80-90", q]
                for s, e, q in itertools.product(
                    SERIES, ("older, 1%", "older, 2%", "separate, 1%"), QUANTITIES[:2]
                )
            ]
        )
        for m in models
    }
    print(
        "\nRule 4: average error at 80-90 over older and separate effects, single and last years: "
        + ", ".join(f"{m} {v:.3f}" for m, v in means.items())
        + f". Recommended by rule 3: {', '.join(recommended) or 'none'}."
    )


if __name__ == "__main__":
    main()
