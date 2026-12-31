"""How often ``TensorMIModel``'s 95% improvement band contains the truth, on simulated blocks.

ADR-187 measured this beside the penalized model that ADR-271 deleted. The half about
``TensorMIModel``, whose bands the CLI and the dashboard show, is kept here unchanged: the same
truths, seeds, basis and bounds. It is a measurement of this model against a known truth, not a
comparison with ``mgcv``.
"""

import functools
from collections.abc import Callable

import numpy as np
import polars as pl
import pytest

from polaris_re.analytics.experience_gam import TensorMIModel, mi_surface_from_design

# The subject of this file is deprecated.
pytestmark = pytest.mark.filterwarnings("ignore:.*ADR-280:DeprecationWarning")

_AGES = np.arange(25, 96, dtype=np.int64)
_YEARS = np.arange(2012, 2020, dtype=np.int64)
_EXPOSURE = 6.0e4
_REPLICATES = 200
"""The Monte-Carlo standard error of one cell's coverage is about 1.5 points at 95%."""


def _constant_mi(age: float, year: int) -> float:
    return 0.015


def _quadratic_mi(age: float, year: int) -> float:
    """Quadratic in the year, so the log rate is a cubic, which ``bs(df=3)`` holds exactly."""
    return 0.015 + 0.006 * ((year - 2015.5) / 3.5) ** 2


def _sine_mi(age: float, year: int) -> float:
    """One full cycle in eight years, which the basis cannot follow. It measures bias."""
    return 0.015 + 0.010 * float(np.sin(2.0 * np.pi * (year - 2012) / 8.0))


_TRUTHS: dict[str, Callable[[float, int], float]] = {
    "constant": _constant_mi,
    "quadratic": _quadratic_mi,
    "sine": _sine_mi,
}


def _cells(mi: Callable[[float, int], float], seed: int) -> pl.DataFrame:
    """One Poisson draw of an ILEC-shaped age by year block with a known improvement."""
    rng = np.random.default_rng(seed)
    rows: list[tuple[int, int, float, float, float]] = []
    for age in _AGES:
        q0 = 0.004 * float(np.exp(0.08 * (float(age) - 45.0)))
        actual = q0
        for year in _YEARS:
            if int(year) > int(_YEARS.min()):
                actual *= 1.0 - mi(float(age), int(year))
            deaths = float(rng.poisson(_EXPOSURE * actual))
            rows.append((int(age), int(year), q0, _EXPOSURE, deaths))
    return pl.DataFrame(
        rows,
        schema=["attained_age", "calendar_year", "q_base", "central_exposure", "death_count"],
        orient="row",
    )


@functools.cache
def _coverage(kind: str) -> tuple[float, float, float]:
    """(overall, ages up to 50, ages from 80) share of cells whose band holds the truth."""
    mi = _TRUTHS[kind]
    truth = np.array([[mi(float(a), int(y)) for y in _YEARS[1:]] for a in _AGES], dtype=np.float64)
    hits = np.zeros_like(truth)
    for replicate in range(_REPLICATES):
        fit = TensorMIModel(_cells(mi, seed=1000 + replicate), age_df=6, year_df=3).fit()
        surface = fit.improvement_surface(ages=_AGES, years=_YEARS)
        hits += ((surface.mi_lower <= truth) & (truth <= surface.mi_upper)).astype(np.float64)
    cover = hits / _REPLICATES
    return (
        float(cover.mean()),
        float(cover[_AGES <= 50].mean()),
        float(cover[_AGES >= 80].mean()),
    )


@pytest.mark.parametrize("kind", ["constant", "quadratic"])
def test_the_band_covers_a_truth_the_basis_can_hold(kind: str) -> None:
    """ADR-187 measured 0.9567 / 0.9589 / 0.9475 (constant) and 0.9586 / 0.9574 / 0.9533
    (quadratic) overall, at young ages and at old ages."""
    overall, young, old = _coverage(kind)
    assert 0.93 <= overall <= 0.98
    assert young >= 0.93
    assert old >= 0.93


def test_the_band_does_not_cover_a_truth_the_basis_cannot_hold() -> None:
    """The limit of the result above: 0.8461 overall and 0.6687 from age 80 (ADR-187)."""
    overall, _, old = _coverage("sine")
    assert overall < 0.90
    assert old < 0.80


def test_the_band_widens_with_the_square_root_of_the_covariance() -> None:
    """Four times the covariance doubles the half-width of ``log(1 - MI)``, for any design."""
    rng = np.random.default_rng(271)
    ages, years = _AGES[:4], _YEARS[:5]
    design = rng.normal(scale=0.1, size=(len(ages) * len(years), 3))
    coef = np.array([0.2, -0.1, 0.05], dtype=np.float64)
    root = rng.normal(scale=0.1, size=(3, 3))
    cov = root @ root.T

    one = mi_surface_from_design(design, coef, cov, ages, years, 0.95)
    four = mi_surface_from_design(design, coef, 4.0 * cov, ages, years, 0.95)
    np.testing.assert_allclose(four.mi_grid, one.mi_grid, rtol=1e-12)
    half_one = np.log1p(-one.mi_lower) - np.log1p(-one.mi_grid)
    half_four = np.log1p(-four.mi_lower) - np.log1p(-four.mi_grid)
    np.testing.assert_allclose(half_four, 2.0 * half_one, rtol=1e-9)
