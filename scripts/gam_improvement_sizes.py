#!/usr/bin/env python3
"""Slice R2-b: which spline sizes should the ``hgam`` improvement model use by default (ADR-273)?

Made-up data with a known improvement ``MI_x(y)``. The older ``TensorMIModel`` and the ``hgam``
model at four settings are fitted to the same draws and each is compared with the truth. The
settings, draws, bounds and rule below were committed before the first run. A miss is a result.

    uv run python scripts/gam_improvement_sizes.py            # under a minute on four cores
    uv run python scripts/gam_improvement_sizes.py --deck     # the recovery deck, without noise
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

from polaris_re.analytics.experience_contract import MISurface
from polaris_re.analytics.experience_gam import TensorMIModel
from polaris_re.analytics.experience_hgam import SplineSizes, fit_improvement
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_markdown,
)

# --- fixed before the first run -----------------------------------------------------------------

OLD: Final = "TensorMIModel"
SETTINGS: Final[dict[str, SplineSizes]] = {
    "A": SplineSizes(age=8, year=5, interaction=(5, 5)),  # the dashboard's default
    "B": SplineSizes(age=8, year=5, interaction=(8, 5)),
    "C": SplineSizes(age=8, year=5, interaction=(12, 7)),  # ADR-267's post-hoc setting
    "D": SplineSizes(age=20, year=7, interaction=(12, 7)),
}
"""Smallest first."""

SEEDS: Final = tuple(20261229 + i for i in range(20))
"""Not used by ADR-263 or ADR-267, whose results suggested setting C."""

Z_BOUND: Final = 4.5
MAX_Z_MISSES: Final = 1
MIN_COVERAGE: Final = 0.90
MAX_RMSE_RATIO: Final = 1.10

AGES: Final = np.arange(40, 71)
YEARS: Final = np.arange(2005, 2021)


def _logistic(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


# ``-log(1 - MI)`` at (age, year), where year is the year the step ends in.
TRUTHS: Final[dict[str, Callable[[np.ndarray, np.ndarray], np.ndarray]]] = {
    "flat": lambda a, y: np.full(a.shape, 0.015, dtype=np.float64),
    "age-declining": lambda a, y: 0.025 - 0.020 * (a - 40.0) / 30.0,
    "sharp in age": lambda a, y: 0.01 + 0.04 * _logistic((a - 55.0) / 2.0),
    "slowdown in 2012": lambda a, y: 0.025 - 0.020 * _logistic(y - 2012.0),
}
EXPOSURES: Final[dict[str, Callable[[np.ndarray], np.ndarray]]] = {
    "even": lambda a: np.full(a.shape, 5.0e4, dtype=np.float64),
    "peaked": lambda a: 5.0e4 * np.exp(-(((a - 52.0) / 10.0) ** 2)),
}


def truth_grid(truth: str) -> np.ndarray:
    """``-log(1 - MI)`` on ages by ``YEARS[1:]``."""
    age, year = np.meshgrid(AGES.astype(np.float64), YEARS[1:].astype(np.float64), indexing="ij")
    return TRUTHS[truth](age, year)


def draw(truth: str, exposure: str, seed: int) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    steps = np.concatenate([np.zeros((AGES.size, 1)), truth_grid(truth)], axis=1)
    age = np.repeat(AGES.astype(np.float64), YEARS.size)
    q_base = 0.004 * np.exp(0.08 * (age - 45.0))
    lives = EXPOSURES[exposure](age)
    mean = lives * q_base * np.exp(-np.cumsum(steps, axis=1)).ravel()
    return pl.DataFrame(
        {
            "attained_age": age.astype(np.int64),
            "calendar_year": np.tile(YEARS, AGES.size),
            "central_exposure": lives,
            "death_count": rng.poisson(mean).astype(np.float64),
            "q_base": q_base,
        }
    )


CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes MI_x(y) from a closed form; fit_improvement (hgam) computes it "
        "from a Poisson draw of that data; compared at each age and year and on whether the 95% "
        "band holds the truth. TensorMIModel is fitted to the same draws. Closed-form truth "
        "recovery, not mgcv parity."
    ),
    quantities=(
        *(
            ComparedQuantity(
                quantity=name,
                left_producer="scripts/gam_improvement_sizes.py closed form",
                right_producer="experience_hgam.fit_improvement on a draw",
                provenance=ComparisonProvenance.INDEPENDENT,
            )
            for name in ("error", "coverage", "worst z")
        ),
        ComparedQuantity(
            quantity="difference from the older model",
            left_producer="experience_hgam.fit_improvement",
            right_producer="experience_gam.TensorMIModel",
            provenance=ComparisonProvenance.MEASUREMENT,
        ),
    ),
)

# --- the measurement ----------------------------------------------------------------------------


def _fit(model: str, cells: pl.DataFrame) -> MISurface:
    if model == OLD:
        return TensorMIModel(cells).fit().improvement_surface()
    return fit_improvement(cells, sizes=SETTINGS[model]).improvement_surface()


def measure(case: tuple[str, str, int]) -> dict[str, dict[str, float]]:
    """Every model on one draw. ``failed`` is 1 where the fit raised."""
    truth, exposure, seed = case
    warnings.simplefilter("ignore")
    cells, step = draw(truth, exposure, seed), truth_grid(truth)
    mi_true = 1.0 - np.exp(-step)
    width = 2.0 * NormalDist().inv_cdf(0.975)
    out: dict[str, dict[str, float]] = {}
    old: np.ndarray | None = None
    for model in (OLD, *SETTINGS):
        start = time.perf_counter()
        try:
            s = _fit(model, cells)
        except PolarisComputationError:
            out[model] = {"failed": 1.0}
            continue
        seconds = time.perf_counter() - start
        if model == OLD:
            old = s.mi_grid
        # On the log scale, where the band is symmetric: se of eta(x, y) - eta(x, y-1).
        se = (np.log1p(-s.mi_lower) - np.log1p(-s.mi_upper)) / width
        change = s.mi_grid - old if old is not None else np.full(mi_true.shape, np.nan)
        out[model] = {
            "failed": 0.0,
            "z": float(np.max(np.abs(np.log1p(-s.mi_grid) + step) / se)),
            "coverage": float(np.mean((s.mi_lower <= mi_true) & (mi_true <= s.mi_upper))),
            "sse": float(np.mean((s.mi_grid - mi_true) ** 2)),
            "half_width": float(np.mean(s.mi_upper - s.mi_lower) / 2.0),
            "change_ms": float(np.mean(change**2)),
            "change_max": float(np.max(np.abs(change))),
            "seconds": seconds,
        }
    return out


def verdict(row: dict[str, float], old: dict[str, float]) -> list[str]:
    """The bounds a setting misses on one truth and exposure."""
    missed = []
    if row["failed"] > 0:
        missed.append("failed fits")
    if row["z_misses"] > MAX_Z_MISSES:
        missed.append("z")
    if row["coverage"] < MIN_COVERAGE:
        missed.append("coverage")
    if row["rmse"] > MAX_RMSE_RATIO * old["rmse"]:
        missed.append("error")
    return missed


def summarise(draws: list[dict[str, dict[str, float]]], model: str) -> dict[str, float]:
    rows = [d[model] for d in draws]
    ok = [r for r in rows if not r["failed"]]

    def mean(key: str) -> float:
        return float(np.mean([r[key] for r in ok]))

    return {
        "failed": float(len(rows) - len(ok)),
        "z_misses": float(sum(r["z"] > Z_BOUND for r in ok)),
        "z_max": max(r["z"] for r in ok),
        "coverage": mean("coverage"),
        "rmse": mean("sse") ** 0.5,
        "half_width": mean("half_width"),
        "change_rms": mean("change_ms") ** 0.5,
        "change_max": max(r["change_max"] for r in ok),
        "seconds": float(np.median([r["seconds"] for r in ok])),
    }


def recovery_deck() -> None:
    """The truths of ``polaris benchmark``'s recovery deck, without noise (not pre-registered).

    The deck's own tolerance is 1e-6. Its age-declining truth is straight in age for ``MI``; the
    last row is the same truth made straight for ``log(1 - MI)``, which is what a penalty keeps.
    """
    ages, years = np.arange(40, 86), np.arange(2005, 2021)
    age, year = (g.ravel().astype(np.float64) for g in np.meshgrid(ages, years, indexing="ij"))
    q_base = 0.0007 + 0.00005 * 10.0 ** (0.04 * age)
    share = (age - 40.0) / 45.0
    ends = np.log1p(-np.array([0.020, 0.005], dtype=np.float64))
    truths = {
        "flat": np.full(age.shape, 0.015, dtype=np.float64),
        "age-declining, as in the deck": 0.020 - 0.015 * share,
        "age-declining, straight on the log scale": -np.expm1(
            ends[0] + (ends[1] - ends[0]) * share
        ),
    }
    print("| truth | setting | largest error in MI |\n|---|---|---|")
    for name, mi in truths.items():
        cells = pl.DataFrame(
            {
                "attained_age": age.astype(np.int64),
                "calendar_year": year.astype(np.int64),
                "central_exposure": np.full(age.shape, 1.0e5, dtype=np.float64),
                "death_count": 1.0e5 * q_base * (1.0 - mi) ** (year - 2005.0),
                "q_base": q_base,
            }
        )
        for setting, sizes in SETTINGS.items():
            fitted = fit_improvement(cells, sizes=sizes).improvement_surface()
            error = np.max(np.abs(fitted.mi_grid - mi.reshape(ages.size, -1)[:, 1:]))
            print(f"| {name} | {setting} | {error:.1e} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    parser.add_argument("--deck", action="store_true", help="only the recovery deck")
    args = parser.parse_args()
    if args.deck:
        recovery_deck()
        return
    cases = [(t, e, s) for t in TRUTHS for e in EXPOSURES for s in SEEDS]
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    with ProcessPoolExecutor(args.workers, multiprocessing.get_context("spawn")) as pool:
        results = dict(zip(cases, pool.map(measure, cases, chunksize=4), strict=True))

    print(evidence_markdown(CLAIM))
    print(
        f"\n{len(SEEDS)} draws a row. MI figures in percentage points.\n\n"
        "| truth | exposure | model | error (RMS) | coverage | worst z | z > 4.5 | band half-width "
        "| RMS / largest difference from the older model | s/fit | misses |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    misses: dict[str, int] = dict.fromkeys(SETTINGS, 0)
    for truth in TRUTHS:
        for exposure in EXPOSURES:
            draws = [results[truth, exposure, s] for s in SEEDS]
            old = summarise(draws, OLD)
            for model in (OLD, *SETTINGS):
                r = summarise(draws, model)
                missed = [] if model == OLD else verdict(r, old)
                if missed:
                    misses[model] += 1
                change = f"{100 * r['change_rms']:.2f} / {100 * r['change_max']:.2f}"
                print(
                    f"| {truth} | {exposure} | {model} | {100 * r['rmse']:.3f} | "
                    f"{r['coverage']:.3f} | {r['z_max']:.2f} | {r['z_misses']:.0f} | "
                    f"{100 * r['half_width']:.2f} | {'' if model == OLD else change} | "
                    f"{r['seconds']:.2f} | {', '.join(missed)} |"
                )
    print("\nRows of 8 with a missed bound: " + ", ".join(f"{k} {n}" for k, n in misses.items()))
    passed = [k for k, n in misses.items() if n == 0]
    print(f"Smallest setting that misses none: {passed[0] if passed else 'none'}")


if __name__ == "__main__":
    main()
