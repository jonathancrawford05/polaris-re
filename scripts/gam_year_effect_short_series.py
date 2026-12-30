"""Does an age-varying year effect make short series better (ADR-279, second test)?

    uv run python scripts/gam_year_effect_short_series.py     # about 40 minutes on four cores

The first test (``gam_year_effect_by_age.py``) set its rules for 30 years of data, and there the
default held. On 8 years it did not, and *slope* did better, which its rules did not ask about. So
this test asks about 8 years of data, where years are good or bad equally at all ages, more at older
ages, differently for young and old, or separately for the youngest.
Three models are fitted to the same draws:

- the default, ``s(year_effect, bs="re")``;
- *slope*, with a second effect for each year that changes in a straight line with age;
- *levelled*, the same, but level below age 60, so that it does not reach far from the ages where
  the deaths are.

The improvement leaves each of these terms out. It is scored by age group against the underlying
improvement. Closed-form truth, not ``mgcv`` parity. Prints Markdown. The settings, seeds, bounds
and rules below were committed before the first run, and after the first test and a run of
``check_year_effect_by_age.py`` on the maintainer's machine. The seeds are new. A miss is a result.
Before that this script was tried on seeds 1 and 2, to see that it works. After the first try, rule
2 was given its allowance for chance: with 240 cells a candidate, some pass a limit by chance alone.
Nothing else changed.
"""

import argparse
import itertools
import multiprocessing
import os
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from typing import Final

import numpy as np
import polars as pl
from gam_year_effect_by_age import AGES, SLOPE, Scores, by_age, score, underlying

from polaris_re.analytics.experience_hgam import fit_improvement
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)

# --- fixed before the first run -----------------------------------------------------------------

GROUPS: Final[dict[str, slice]] = {
    "40-49": slice(0, 10),
    "50-69": slice(10, 30),
    "70-79": slice(30, 40),
    "80-90": slice(40, 51),
}
MAIN: Final = "8 years, large"
SERIES: Final[dict[str, tuple[int, int, float, float, int]]] = {
    MAIN: (2012, 2019, 5.0e5, 2.0, 80),
    "8 years, small": (2012, 2019, 1.0e4, 2.0, 40),
    "6 years, large": (2014, 2019, 5.0e5, 2.0, 40),
    "30 years, large": (1990, 2019, 5.0e5, 5.0, 20),
}
"""First and last year, deaths a year, variance over mean within a cell, and seeds. Each seed is
drawn for both truths. The last three are there to show harm, not benefit."""
FIRST_SEED: Final = 20269000
"""Not used by an earlier study."""

EFFECTS: Final[dict[str, tuple[str, float]]] = {
    "none": ("equal", 0.0),
    "equal, 1%": ("equal", 0.01),
    "older, 1%": ("older", 0.01),
    "separate, 1%": ("separate", 0.01),
    "young apart, 1%": ("young apart", 0.01),
}
"""How a year's effect varies by age, and the standard deviation of its size on log deaths. The
first three patterns are those of the first test. In "young apart" the effect grows with age as in
"older", but fades out below 55, where the ages have an independent effect instead."""
UNEQUAL: Final = ("older, 1%", "separate, 1%", "young apart, 1%")

TRUTHS: Final = ("sharp in age", "slowdown halfway")
QUANTITIES: Final = ("single years", "last year", "window")

MIN_COVERAGE: Final = 0.85
MAX_COVERAGE_LOSS: Final = 0.03
MAX_RMSE_RATIO: Final = 1.10
MAX_RMSE_RISE: Final = 0.02
"""In percentage points. The first test counted a miss at 0.17 against 0.16 points, which is a
difference that no reader of a rate would see. Here an error is worse only past both limits."""

DEFAULT: Final = "default"
LEVELLED: Final = "levelled"
MODELS: Final = (DEFAULT, SLOPE, LEVELLED)

# Rules. A cell is a series, an effect, an age group and a quantity.
# 1. Benefit, on 8 years with many deaths, at 80-90, over the three unequal patterns and for single
#    years and the last year (6 cells): the candidate's error is at least 10% lower on average (the
#    geometric mean of the ratios), its coverage at least 3 points higher on average, and in no
#    cell more than 2 points lower.
# 2. Harm, in every cell of every series: the error is not worse (more than 1.10 times the default's
#    and more than 0.02 points higher), and coverage is not both below 85% and more than 3 points
#    below the default's. A difference counts only beyond 2 standard errors, taken over the draws,
#    of the draw's squared error or coverage less the default's. And no failed fit where the default
#    fits.
# 3. A candidate is recommended as the default if it meets rules 1 and 2. If only cells of the
#    30-year series break rule 2, it is recommended for short series alone.
# 4. If both are recommended, slope, the simpler one, unless levelled's error is more than 10% lower
#    over rule 1's cells, by the same geometric mean.


def _logistic(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes the underlying improvement from a closed form; each model computes "
        "it from a draw with yearly effects and extra variation; compared by age group and on "
        "whether the 95% band holds the truth. Closed-form truth recovery, not mgcv parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="scripts/gam_year_effect_short_series.py closed form",
            right_producer="each model on a draw",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage")
    ),
)

# --- the measurement ----------------------------------------------------------------------------

type Case = tuple[str, str, str, int]


def yearly_effects(kind: str, rng: np.random.Generator, n_years: int) -> np.ndarray:
    """On ``AGES`` by year, for a size of 1."""
    old, young = rng.standard_normal((2, n_years))
    rise = _logistic((AGES - 75.0) / 5.0)
    if kind == "equal":
        return np.tile(old, (AGES.size, 1))
    if kind == "separate":
        return np.outer(rise, old) + np.outer(1.0 - rise, young)
    older = np.outer(0.5 + 0.9 * rise, old)
    if kind == "older":
        return older
    adult = _logistic((AGES - 55.0) / 2.0)[:, None]
    return adult * older + (1.0 - adult) * young


def draw(series: str, effect: str, truth: str, seed: int) -> pl.DataFrame:
    first, last, deaths_a_year, variation, _seeds = SERIES[series]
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


def measure(case: Case) -> tuple[Case, dict[str, tuple[Scores, float] | None]]:
    """Every model on one draw, with its seconds. None is a failed fit."""
    series, _effect, truth, _seed = case
    warnings.simplefilter("ignore")
    first, last = SERIES[series][:2]
    cells = draw(*case)
    true = -underlying(truth, np.arange(first, last + 1))
    out: dict[str, tuple[Scores, float] | None] = dict.fromkeys(MODELS)
    clock = time.perf_counter()
    try:
        # Since ADR-279 *slope* is what the product fits without this argument.
        default = fit_improvement(cells, year_effect_by_age=False)
    except PolarisComputationError:
        return case, out
    out[DEFAULT] = (score(default, true, first, last, GROUPS), time.perf_counter() - clock)
    for model in (SLOPE, LEVELLED):
        clock = time.perf_counter()
        # The term is centred where the deaths are, after levelling.
        seen = cells
        if model == LEVELLED:
            seen = cells.with_columns(pl.col("attained_age").clip(lower_bound=60))
        try:
            fit = by_age(default, seen, SLOPE)
        except PolarisComputationError:
            continue
        out[model] = (score(fit, true, first, last, GROUPS), time.perf_counter() - clock)
    return case, out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    parser.add_argument("--first-seed", type=int, default=FIRST_SEED)
    parser.add_argument("--seeds", type=int, help="Fewer seeds a series, to try the script.")
    args = parser.parse_args()
    seeds = {
        s: range(args.first_seed, args.first_seed + (args.seeds or v[4])) for s, v in SERIES.items()
    }
    cases: list[Case] = [
        (s, e, t, seed) for s in SERIES for e in EFFECTS for t in TRUTHS for seed in seeds[s]
    ]
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    results = {}
    with ProcessPoolExecutor(args.workers, multiprocessing.get_context("spawn")) as pool:
        for case, out in pool.map(measure, cases, chunksize=2):
            results[case] = out
            if len(results) % 100 == 0:
                print(f"{len(results)} of {len(cases)} draws", file=sys.stderr, flush=True)

    type Key = tuple[str, str, str, str, str]
    error: dict[Key, float] = {}
    cover: dict[Key, float] = {}
    by_draw: dict[Key, np.ndarray] = {}
    failed: dict[tuple[str, str, str], int] = {}
    seconds: dict[tuple[str, str], list[float]] = {}
    for series, effect, model in itertools.product(SERIES, EFFECTS, MODELS):
        draws = [results[series, effect, t, s] for t in TRUTHS for s in seeds[series]]
        # Compared where every model fitted, so that a hard draw counts for all or none.
        ok = [d for d in draws if all(d[m] is not None for m in MODELS)]
        failed[series, effect, model] = sum(
            d[model] is None and d[DEFAULT] is not None for d in draws
        )
        fitted = [d[model] for d in ok]
        seconds.setdefault((series, model), []).extend(f[1] for f in fitted if f is not None)
        for group, quantity in itertools.product(GROUPS, QUANTITIES):
            key = (series, effect, model, group, quantity)
            by_draw[key] = np.array([f[0][group, quantity] for f in fitted if f is not None])
            mse, cover[key], _half = (float(x) for x in by_draw[key].mean(axis=0))
            error[key] = 100.0 * mse**0.5

    print(evidence_headline(CLAIM))
    print(
        "\nError (RMS) in percentage points of annual improvement / coverage of the 95% band, over "
        "the two truths. Draws a row: "
        + ", ".join(f"{s} {len(seeds[s]) * len(TRUTHS)}" for s in SERIES)
        + ".\n"
    )
    heads = [f"{q}, {g}" for q in QUANTITIES for g in GROUPS]
    print("| series | yearly effect | model | " + " | ".join(heads) + " |")
    print("|---" * (3 + len(heads)) + "|")
    for series, effect, model in itertools.product(SERIES, EFFECTS, MODELS):
        keys = [(series, effect, model, g, q) for q in QUANTITIES for g in GROUPS]
        row = " | ".join(f"{error[k]:.2f} / {cover[k]:.2f}" for k in keys)
        note = f" ({failed[series, effect, model]} failed)" * bool(failed[series, effect, model])
        print(f"| {series} | {effect} | {model}{note} | {row} |")

    print("\nMedian seconds a fit, with its scoring. The default's include the Poisson fit that")
    print("decides the family, which the other two take over:\n")
    for series in SERIES:
        print(
            f"- {series}: " + ", ".join(f"{m} {np.median(seconds[series, m]):.1f}" for m in MODELS)
        )

    ratio: dict[str, float] = {}
    recommended = {}
    for model in (SLOPE, LEVELLED):
        cells = [
            (MAIN, e, m, "80-90", q) for e in UNEQUAL for q in QUANTITIES[:2] for m in (model,)
        ]
        base = [(s, e, DEFAULT, g, q) for s, e, _m, g, q in cells]
        ratio[model] = float(
            np.exp(np.mean([np.log(error[c] / error[b]) for c, b in zip(cells, base, strict=True)]))
        )
        gain = [cover[c] - cover[b] for c, b in zip(cells, base, strict=True)]
        benefit = ratio[model] <= 0.9 and np.mean(gain) >= 0.03 and min(gain) >= -0.02
        print(
            f"\nRule 1, {model}: {'met' if benefit else 'not met'}. Error {ratio[model]:.2f} times "
            f"the default's, coverage {100 * np.mean(gain):+.1f} points on average and "
            f"{100 * min(gain):+.1f} at worst."
        )
        harm: dict[str, list[str]] = {}
        for series, effect in itertools.product(SERIES, EFFECTS):
            if failed[series, effect, model]:
                harm.setdefault(series, []).append(f"{effect}: failed fits")
            for group, q in itertools.product(GROUPS, QUANTITIES):
                new, old = (series, effect, model, group, q), (series, effect, DEFAULT, group, q)
                gap = by_draw[new] - by_draw[old]
                worse_error, worse_cover, _ = (
                    np.abs(gap.mean(axis=0)) > 2.0 * gap.std(axis=0, ddof=1) / len(gap) ** 0.5
                )
                if worse_error and error[new] > max(
                    MAX_RMSE_RATIO * error[old], error[old] + MAX_RMSE_RISE
                ):
                    text = f"error {error[new]:.2f} against {error[old]:.2f}"
                    harm.setdefault(series, []).append(f"{effect}, {q} at {group}: {text}")
                if worse_cover and cover[new] < min(MIN_COVERAGE, cover[old] - MAX_COVERAGE_LOSS):
                    text = f"covered {cover[new]:.2f} against {cover[old]:.2f}"
                    harm.setdefault(series, []).append(f"{effect}, {q} at {group}: {text}")
        print(f"\nRule 2, {model}: {'broken' if harm else 'met'}.")
        for series, lines in harm.items():
            print(f"- {series}: " + "; ".join(lines))
        short = benefit and set(harm) <= {"30 years, large"}
        recommended[model] = short
        verdict = "not recommended"
        if short:
            verdict = "recommended for short series alone" if harm else "recommended as the default"
        print(f"\nRule 3: {model} is {verdict}.")
    choice = "neither"
    if any(recommended.values()):
        better = recommended[LEVELLED] and (
            not recommended[SLOPE] or ratio[LEVELLED] < 0.9 * ratio[SLOPE]
        )
        choice = LEVELLED if better else SLOPE
    print(
        f"\nRule 4: error over rule 1's cells, against the default: slope {ratio[SLOPE]:.2f}, "
        f"levelled {ratio[LEVELLED]:.2f}. Choice: {choice}."
    )


if __name__ == "__main__":
    main()
