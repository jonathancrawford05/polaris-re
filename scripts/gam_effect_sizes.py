#!/usr/bin/env python3
"""Slice R2-c: how large should the duration spline of ``fit_effects`` be (ADR-274)?

Made-up data with a known A/E by age and by duration. The older ``ExperienceGAM`` and the ``hgam``
model with three duration sizes are fitted to the same draws, and each effect is compared with the
truth. The age size is the one the maintainer chose in ADR-273. The settings, draws, bounds and
rule below were committed before the first run. A miss is a result.

    uv run python scripts/gam_effect_sizes.py            # a few minutes on four cores
"""

import argparse
import multiprocessing
import os
import time
import warnings
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from statistics import NormalDist
from typing import Final

import numpy as np
import polars as pl

from polaris_re.analytics.experience_gam import ExperienceGAM
from polaris_re.analytics.experience_hgam import SplineSizes, fit_effects
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)

# --- fixed before the first run -----------------------------------------------------------------

OLD: Final = "ExperienceGAM"
SETTINGS: Final = {f"k = {k}": SplineSizes(duration=k) for k in (5, 10, 20)}
"""Smallest first. 20 is every distinct duration in the data."""

SEEDS: Final = tuple(20261230 + i for i in range(100))
"""100 and not ADR-273's 20: where the truth is a straight line a band holds nearly all of it or
nearly none, so the mean coverage of a few draws is noisy."""

Z_BOUND: Final = 4.5
MAX_Z_SHARE: Final = 0.05
MIN_COVERAGE: Final = 0.90
MAX_RMSE_RATIO: Final = 1.10

AGES: Final = np.arange(40, 71)
DURATIONS: Final = np.arange(1, 21)

AGE_TRUTHS: Final[dict[str, Callable[[np.ndarray], np.ndarray]]] = {
    "line": lambda a: 0.01 * (a - 55.0),
    "hump": lambda a: 0.30 * np.exp(-(((a - 50.0) / 6.0) ** 2)),
}
DURATION_TRUTHS: Final[dict[str, Callable[[np.ndarray], np.ndarray]]] = {
    "flat": lambda d: np.zeros(d.shape, dtype=np.float64),
    "wears off": lambda d: -0.60 * np.exp(-(d - 1.0) / 3.0),
}
"""``log(A/E)``. The second is what a base table with too short a select period leaves behind."""
EXPOSURES: Final[dict[str, Callable[[np.ndarray, np.ndarray], np.ndarray]]] = {
    "even": lambda a, d: np.full(a.shape, 2.0e3, dtype=np.float64),
    "thinning": lambda a, d: 6.0e3 * np.exp(-(((a - 52.0) / 10.0) ** 2) - (d - 1.0) / 8.0),
}

CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes log(A/E) by age and by duration from closed forms; fit_effects "
        "(hgam) computes the same effects from a Poisson draw of that data; compared across each "
        "feature's range and on whether the 95% band holds the truth. ExperienceGAM is fitted to "
        "the same draws. Closed-form truth recovery, not mgcv parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="scripts/gam_effect_sizes.py closed form",
            right_producer="experience_hgam.fit_effects on a draw",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage", "worst z")
    ),
)

# --- the measurement ----------------------------------------------------------------------------


def draw(age_truth: str, duration_truth: str, exposure: str, seed: int) -> pl.DataFrame:
    age, duration = (
        g.ravel().astype(np.float64) for g in np.meshgrid(AGES, DURATIONS, indexing="ij")
    )
    q_base = 0.004 * np.exp(0.08 * (age - 45.0))
    lives = EXPOSURES[exposure](age, duration)
    log_ae = AGE_TRUTHS[age_truth](age) + DURATION_TRUTHS[duration_truth](duration)
    rng = np.random.default_rng(seed)
    return pl.DataFrame(
        {
            "attained_age": age.astype(np.int64),
            "duration_months": (12.0 * duration).astype(np.int64),
            "central_exposure": lives,
            "death_count": rng.poisson(lives * q_base * np.exp(log_ae)).astype(np.float64),
            "q_base": q_base,
        }
    )


def measure(case: tuple[str, str, str, int]) -> dict[str, dict[str, dict[str, float]]]:
    """Every model on one draw: model, then feature, then its figures. Empty where the fit raised."""
    age_truth, duration_truth, exposure, seed = case
    warnings.simplefilter("ignore")
    cells = draw(age_truth, duration_truth, exposure, seed)
    age_at, duration_at = float(np.median(AGES)), float(np.median(DURATIONS))
    width = 2.0 * NormalDist().inv_cdf(0.975)
    out: dict[str, dict[str, dict[str, float]]] = {}
    for model in (OLD, *SETTINGS):
        start = time.perf_counter()
        try:
            fitted = (
                ExperienceGAM(cells).fit()
                if model == OLD
                else fit_effects(cells, sizes=SETTINGS[model])
            )
        except PolarisComputationError:
            out[model] = {}
            continue
        effects = fitted.all_effects(grid_points=39)
        seconds = time.perf_counter() - start
        out[model] = {}
        for feature in ("attained_age", "duration_years"):
            e = effects.filter(pl.col("feature") == feature)
            x = e["x_value"].to_numpy()
            by_age = feature == "attained_age"
            truth = AGE_TRUTHS[age_truth](x if by_age else np.full(x.shape, age_at)) + (
                DURATION_TRUTHS[duration_truth](np.full(x.shape, duration_at) if by_age else x)
            )
            low, mid, high = (np.log(e[c].to_numpy()) for c in ("lower", "multiplier", "upper"))
            out[model][feature] = {
                "sse": float(np.mean((mid - truth) ** 2)),
                "coverage": float(np.mean((low <= truth) & (truth <= high))),
                "z": float(np.max(np.abs(mid - truth) / ((high - low) / width))),
                "half_width": float(np.mean(high - low) / 2.0),
                "seconds": seconds,
            }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    workers = parser.parse_args().workers
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    groups = [(a, d, e) for a in AGE_TRUTHS for d in DURATION_TRUTHS for e in EXPOSURES]
    cases = [(*g, s) for g in groups for s in SEEDS]
    with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn")) as pool:
        results = dict(zip(cases, pool.map(measure, cases, chunksize=8), strict=True))

    print(evidence_headline(CLAIM))
    print(
        f"\n{len(SEEDS)} draws a row. Error and band on the log scale, times 100: about percent of "
        "A/E.\n\n| age / duration truth | exposure | effect | model | error (RMS) | coverage | "
        "worst z | share z > 4.5 | band half-width | s/fit | misses |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    misses = dict.fromkeys(SETTINGS, 0)
    for group in groups:
        for feature in ("attained_age", "duration_years"):
            old_rmse = float("nan")
            for model in (OLD, *SETTINGS):
                fits = [results[(*group, s)][model] for s in SEEDS]
                rows = [f[feature] for f in fits if f]
                rmse = float(np.mean([r["sse"] for r in rows])) ** 0.5
                coverage = float(np.mean([r["coverage"] for r in rows]))
                share = float(np.mean([r["z"] > Z_BOUND for r in rows]))
                missed = []
                if model == OLD:
                    old_rmse = rmse
                else:
                    if len(rows) < len(SEEDS):
                        missed.append(f"{len(SEEDS) - len(rows)} failed fits")
                    if share > MAX_Z_SHARE:
                        missed.append("z")
                    if coverage < MIN_COVERAGE:
                        missed.append("coverage")
                    if rmse > MAX_RMSE_RATIO * old_rmse:
                        missed.append("error")
                    misses[model] += bool(missed)
                print(
                    f"| {group[0]} / {group[1]} | {group[2]} | {feature} | {model} | "
                    f"{100 * rmse:.2f} | {coverage:.3f} | {max(r['z'] for r in rows):.2f} | "
                    f"{share:.2f} | {100 * float(np.mean([r['half_width'] for r in rows])):.2f} | "
                    f"{float(np.median([r['seconds'] for r in rows])):.2f} | {', '.join(missed)} |"
                )
    print("\nRows of 16 with a missed bound: " + ", ".join(f"{k}: {n}" for k, n in misses.items()))
    passed = [k for k, n in misses.items() if n == 0]
    print(f"Smallest setting that misses none: {passed[0] if passed else 'none'}")


if __name__ == "__main__":
    main()
