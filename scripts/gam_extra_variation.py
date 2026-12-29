"""Slice R2-d: should ``hgam``'s fits estimate the scale of the data by default (ADR-275)?

    uv run python scripts/gam_extra_variation.py

Real grouped deaths vary more than Poisson counts: the committed HMD and ILEC reports put the
variance at 1.2 to 21.8 times the mean. The cases of ``gam_improvement_sizes.py`` and
``gam_effect_sizes.py`` are drawn again with such variation, and ``hgam`` fits them as Poisson, with
an estimated scale (quasi-Poisson), and by its default, which estimates the scale when a Poisson fit
leaves a dispersion above 1. Closed-form truth, not ``mgcv`` parity. Prints
Markdown; writes nothing. Bounds and seeds were fixed before the first run.
"""

import itertools
import multiprocessing
import os
import warnings
from concurrent.futures import ProcessPoolExecutor
from typing import Final

import gam_effect_sizes as effect_sizes
import gam_improvement_sizes as improvement_sizes
import numpy as np
import polars as pl

from polaris_re.analytics.experience_gam import ExperienceGAM, TensorMIModel
from polaris_re.analytics.experience_hgam import fit_effects, fit_improvement
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)

# --- fixed before the first run -----------------------------------------------------------------

SEEDS: Final = tuple(20264000 + i for i in range(20))
"""The second run's. The first run, at ``b551a99``, had 20263000 onwards and no default rule."""
VARIATION: Final = (1.0, 2.0, 5.0, 20.0)
"""Variance over mean. The committed reports have 1.2 and 2.3 (ILEC), 5.4 and 21.8 (HMD)."""
SPARSE: Final = 0.01
"""One more level of variation 1, with a hundredth of the lives: many cells have no death, which is
where an estimate of the scale is least reliable."""
MIN_COVERAGE: Final = 0.85
MIN_MEAN_COVERAGE: Final = 0.90
"""Over the 8 cases of a row."""
MAX_RMSE_RATIO: Final = 1.10
MODELS: Final = ("older model", "hgam, Poisson", "hgam, estimated scale", "hgam, default")

IMPROVEMENT_CASES: Final = tuple(
    itertools.product(improvement_sizes.TRUTHS, improvement_sizes.EXPOSURES)
)
EFFECT_CASES: Final = tuple(
    itertools.product(effect_sizes.AGE_TRUTHS, effect_sizes.DURATION_TRUTHS, effect_sizes.EXPOSURES)
)

CLAIM: Final = VerificationClaim(
    claim=(
        "The generators compute improvement, and A/E by age and duration, from closed forms; each "
        "model computes them from a draw of that data with extra variation; compared at every "
        "point and on whether the 95% band holds the truth. Closed-form truth recovery, not mgcv "
        "parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="closed forms in gam_improvement_sizes.py and gam_effect_sizes.py",
            right_producer="each model on a draw",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage")
    ),
)

# --- the measurement ----------------------------------------------------------------------------


def vary(mean: np.ndarray, variation: float, seed: int) -> pl.Series:
    """Counts with this mean and ``variation`` times its variance: negative binomial above 1."""
    rng = np.random.default_rng(seed)
    if variation == 1.0:
        counts = rng.poisson(mean)
    else:
        counts = rng.negative_binomial(mean / (variation - 1.0), 1.0 / variation)
    return pl.Series("death_count", counts.astype(np.float64))


def _improvement(case: tuple[str, ...], variation: float, share: float, seed: int) -> list[object]:
    truth, exposure = case
    steps = improvement_sizes.truth_grid(truth)
    cells = improvement_sizes.draw(truth, exposure, seed).with_columns(
        central_exposure=pl.col("central_exposure") * share
    )
    trend = np.exp(-np.cumsum(np.pad(steps, ((0, 0), (1, 0))), axis=1)).ravel()
    mean = cells["central_exposure"].to_numpy() * cells["q_base"].to_numpy() * trend
    cells = cells.with_columns(vary(mean, variation, seed))
    target = 1.0 - np.exp(-steps)
    fits = (
        lambda: TensorMIModel(cells).fit(),
        lambda: fit_improvement(cells, overdispersion=False),
        lambda: fit_improvement(cells, overdispersion=True),
        lambda: fit_improvement(cells),
    )
    out: list[object] = []
    for fit in fits:
        try:
            s = fit().improvement_surface()
        except PolarisComputationError:
            out.append(None)
            continue
        inside = (s.mi_lower <= target) & (target <= s.mi_upper)
        out.append((float(np.mean((s.mi_grid - target) ** 2)), float(np.mean(inside))))
    return out


def _effects(case: tuple[str, ...], variation: float, share: float, seed: int) -> list[object]:
    age_truth = effect_sizes.AGE_TRUTHS[case[0]]
    duration_truth = effect_sizes.DURATION_TRUTHS[case[1]]
    cells = effect_sizes.draw(*case, seed).with_columns(
        central_exposure=pl.col("central_exposure") * share
    )
    age = cells["attained_age"].to_numpy().astype(np.float64)
    duration = cells["duration_months"].to_numpy() / 12.0
    ratio = np.exp(age_truth(age) + duration_truth(duration))
    mean = cells["central_exposure"].to_numpy() * cells["q_base"].to_numpy() * ratio
    cells = cells.with_columns(vary(mean, variation, seed))
    at = {"attained_age": float(np.median(age)), "duration_years": float(np.median(duration))}
    fits = (
        lambda: ExperienceGAM(cells).fit(),
        lambda: fit_effects(cells, overdispersion=False),
        lambda: fit_effects(cells, overdispersion=True),
        lambda: fit_effects(cells),
    )
    out: list[object] = []
    for fit in fits:
        try:
            table = fit().all_effects(grid_points=39)
        except PolarisComputationError:
            out.append(None)
            continue
        x = {name: np.full(table.height, value) for name, value in at.items()}
        for name in at:
            rows = (table["feature"] == name).to_numpy()
            x[name][rows] = table["x_value"].to_numpy()[rows]
        target = age_truth(x["attained_age"]) + duration_truth(x["duration_years"])
        low, mid, high = (np.log(table[c].to_numpy()) for c in ("lower", "multiplier", "upper"))
        inside = (low <= target) & (target <= high)
        out.append((float(np.mean((mid - target) ** 2)), float(np.mean(inside))))
    return out


def measure(job: tuple[str, tuple[str, ...], float, float, int]) -> list[object]:
    warnings.simplefilter("ignore")
    kind, case, variation, share, seed = job
    run = _improvement if kind == "improvement" else _effects
    return run(case, variation, share, seed)


def main() -> None:
    # One thread a worker. Spawned workers import NumPy afresh, so they see this.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "POLARS_MAX_THREADS"):
        os.environ[var] = "1"
    levels = [(1.0, SPARSE), *((v, 1.0) for v in VARIATION)]
    kinds = {"improvement": IMPROVEMENT_CASES, "effects": EFFECT_CASES}
    jobs = [
        (kind, case, *level, seed)
        for kind, cases in kinds.items()
        for case in cases
        for level in levels
        for seed in SEEDS
    ]
    with ProcessPoolExecutor(mp_context=multiprocessing.get_context("spawn")) as pool:
        results = dict(zip(jobs, pool.map(measure, jobs, chunksize=4), strict=True))
    print(evidence_headline(CLAIM))
    print(
        f"\n{len(SEEDS)} draws a case, 8 cases a row. Error is the RMS over all cases, in "
        "percentage points of improvement or percent of A/E; coverage is the mean, and in brackets "
        "the lowest of the cases.\n"
    )
    print("| fit | variance / mean | model | error (RMS) | coverage | failed fits |")
    print("|---|---|---|---|---|---|")
    missed: list[str] = []
    for kind, cases in kinds.items():
        for level in levels:
            label = "1, sparse" if level[1] < 1.0 else f"{level[0]:g}"
            by_case = {}
            for m, model in enumerate(MODELS):
                errors, coverages, failed = [], [], 0
                for case in cases:
                    rows = [results[(kind, case, *level, s)][m] for s in SEEDS]
                    good = np.array([r for r in rows if r is not None])
                    failed += len(rows) - len(good)
                    errors.append(float(np.mean(good[:, 0])))
                    coverages.append(float(np.mean(good[:, 1])))
                by_case[model] = (np.sqrt(errors), coverages, failed)
                print(
                    f"| {kind} | {label} | {model} | {100 * np.mean(errors) ** 0.5:.2f} | "
                    f"{np.mean(coverages):.3f} ({min(coverages):.3f}) | {failed} |"
                )
            error, coverage, failed = by_case[MODELS[3]]
            if np.mean(coverage) < MIN_MEAN_COVERAGE:
                missed.append(f"{kind}, {label}: mean coverage {np.mean(coverage):.3f}")
            for i, case in enumerate(cases):
                where = f"{kind}, {' / '.join(case)}, {label}"
                if coverage[i] < MIN_COVERAGE:
                    missed.append(f"{where}: coverage {coverage[i]:.3f}")
                for other in MODELS[:2]:
                    ratio = error[i] / by_case[other][0][i]
                    if ratio > MAX_RMSE_RATIO:
                        missed.append(f"{where}: error {ratio:.2f} times {other}'s")
            if failed:
                missed.append(f"{kind}, {label}: {failed} failed fits")
    print(f"\nBounds missed by hgam's default: {len(missed)}.")
    for line in missed:
        print(f"- {line}")


if __name__ == "__main__":
    main()
