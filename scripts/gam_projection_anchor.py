"""Slice R2-e: how good is the rate a mortality-improvement projection starts from (ADR-276)?

    uv run python scripts/gam_projection_anchor.py
    uv run python scripts/gam_projection_anchor.py --variation 20

The projection reads only the fitted improvement of the last observed year. Made-up data with a
known improvement (the cases of ``gam_improvement_sizes.py``) is fitted with ``fit_improvement`` and
with the older ``BayesianTensorMIModel``, and that one year is compared with the truth. Closed-form
truth, not ``mgcv`` parity. Prints Markdown; writes nothing. Bounds and seeds were fixed before the
first run.
"""

import argparse
import itertools
import warnings
from concurrent.futures import ProcessPoolExecutor
from typing import Final

import numpy as np
from gam_extra_variation import vary
from gam_improvement_sizes import EXPOSURES, TRUTHS, draw, truth_grid

from polaris_re.analytics.experience_gam import BayesianTensorMIModel
from polaris_re.analytics.experience_hgam import fit_improvement
from polaris_re.core.exceptions import PolarisComputationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)

SEEDS: Final = tuple(20262000 + i for i in range(20))
VARIED_SEEDS: Final = tuple(20265000 + i for i in range(20))
MIN_COVERAGE: Final = 0.90
MIN_VARIED_COVERAGE: Final = 0.85
"""With extra variation, as in ADR-275, amendment 1."""
MAX_RMSE_RATIO: Final = 1.10
MODELS: Final = ("BayesianTensorMIModel", "hgam")

CLAIM: Final = VerificationClaim(
    claim=(
        "The generator computes the last year's MI_x from a closed form; fit_improvement (hgam) "
        "and BayesianTensorMIModel compute it from a Poisson draw of that data; compared at each "
        "age and on whether the 95% band holds the truth. Closed-form truth recovery, not mgcv "
        "parity."
    ),
    quantities=tuple(
        ComparedQuantity(
            quantity=name,
            left_producer="scripts/gam_improvement_sizes.py closed form",
            right_producer="the last step of each model's improvement_surface",
            provenance=ComparisonProvenance.INDEPENDENT,
        )
        for name in ("error", "coverage")
    ),
)


def measure(case: tuple[str, str, int, float]) -> dict[str, tuple[float, float, float] | None]:
    """Per model: mean squared error, coverage and mean half-width of the last step."""
    truth, exposure, seed, variation = case
    warnings.simplefilter("ignore")
    cells = draw(truth, exposure, seed)
    if variation > 1.0:
        steps = np.pad(truth_grid(truth), ((0, 0), (1, 0)))
        expected = cells["central_exposure"].to_numpy() * cells["q_base"].to_numpy()
        mean = expected * np.exp(-np.cumsum(steps, axis=1)).ravel()
        cells = cells.with_columns(vary(mean, variation, seed))
    mi_true = 1.0 - np.exp(-truth_grid(truth)[:, -1])
    out: dict[str, tuple[float, float, float] | None] = {}
    for model in MODELS:
        try:
            fit = fit_improvement(cells) if model == "hgam" else BayesianTensorMIModel(cells).fit()
        except PolarisComputationError:
            out[model] = None
            continue
        s = fit.improvement_surface()
        lower, upper = s.mi_lower[:, -1], s.mi_upper[:, -1]
        out[model] = (
            float(np.mean((s.mi_grid[:, -1] - mi_true) ** 2)),
            float(np.mean((lower <= mi_true) & (mi_true <= upper))),
            float(np.mean(upper - lower)) / 2.0,
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--variation", type=float, default=1.0, help="variance over mean")
    variation = parser.parse_args().variation
    seeds, least = (VARIED_SEEDS, MIN_VARIED_COVERAGE) if variation > 1.0 else (SEEDS, MIN_COVERAGE)
    groups = list(itertools.product(TRUTHS, EXPOSURES))
    cases = [(*group, seed, variation) for group in groups for seed in seeds]
    with ProcessPoolExecutor() as pool:
        results = dict(zip(cases, pool.map(measure, cases, chunksize=4), strict=True))
    print(evidence_headline(CLAIM))
    print(
        f"\n{len(seeds)} draws a row, variance {variation:g} times the mean. Percentage points of "
        "annual improvement in the last year.\n"
    )
    print("| truth | exposure | model | error (RMS) | coverage | band half-width | misses |")
    print("|---|---|---|---|---|---|---|")
    missed_cases = 0
    for group in groups:
        old_rmse = float("nan")
        for model in MODELS:
            fits = [results[(*group, seed, variation)][model] for seed in seeds]
            rows = [f for f in fits if f is not None]
            mse, coverage, half = (float(v) for v in np.mean(np.array(rows), axis=0))
            missed = []
            if model == "hgam":
                if len(rows) < len(seeds):
                    missed.append(f"{len(seeds) - len(rows)} failed fits")
                if coverage < least:
                    missed.append("coverage")
                if mse**0.5 > MAX_RMSE_RATIO * old_rmse:
                    missed.append("error")
                missed_cases += bool(missed)
            else:
                old_rmse = mse**0.5
            print(
                f"| {group[0]} | {group[1]} | {model} | {100 * mse**0.5:.3f} | {coverage:.3f} | "
                f"{100 * half:.2f} | {', '.join(missed)} |"
            )
    print(f"\nhgam misses a bound in {missed_cases} of {len(groups)} cases.")


if __name__ == "__main__":
    main()
