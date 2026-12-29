"""
experience_hgam.py: the mortality-improvement model fitted with the published ``hgam`` package.

:func:`fit_improvement` is what ``TensorMIModel`` is to the older code: grouped cells in, an
:class:`~polaris_re.analytics.experience_contract.MISurface` out (ADR-272, slice R2-b). It fits

    deaths ~ s(attained_age) + s(calendar_year) + ti(attained_age, calendar_year)
             + s(duration_years) + factors + offset(log(exposure * q_base))

by REML through :mod:`polaris_re.gam.hgam_adapter`. The spline sizes ``k`` are upper limits: the
penalty decides how much of them is used, where the older model's ``df`` was used in full.

It keeps the checks the older model made and ``hgam`` does not: a static base, positive expected
deaths in every cell, an error when the fit has not converged, and every candidate factor treated
as categorical, even one stored as numbers.

``hgam`` is an optional extra (GPL-2.0-or-later). It is imported on the first fit, so this module
can be imported without it.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
import polars as pl

from polaris_re.analytics.experience_contract import (
    AMOUNT_MEASURES,
    CANDIDATE_FACTORS,
    COUNT_MEASURES,
    MISurface,
    assert_static_base,
)
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError

if TYPE_CHECKING:
    from polaris_re.gam.hgam_adapter import GamFit

__all__ = ["ImprovementFit", "SplineSizes", "fit_improvement"]

_OFFSET = "log_expected"
_MIN_CR_K = 3
"""The smallest ``k`` of a cubic regression spline."""


@dataclass(frozen=True)
class SplineSizes:
    """Upper limits on the flexibility of each smooth (``mgcv``'s ``k``).

    Each is capped at the number of distinct values in the cells, which is all a spline can use.
    The defaults for age, year and their interaction are the maintainer's choice from the
    measurement in ADR-273.
    """

    age: int = 20
    year: int = 7
    interaction: tuple[int, int] = (12, 7)
    """Age and calendar-year margins of ``ti(attained_age, calendar_year)``."""
    duration: int = 5


@dataclass(frozen=True)
class ImprovementFit:
    """A fitted improvement model. Read it with :meth:`improvement_surface`."""

    fit: "GamFit" = field(repr=False)
    frame: pl.DataFrame = field(repr=False)
    """The cells as fitted, with ``log_expected``, ``duration_years`` and text factors."""
    formula: str
    basis: str
    factors: list[str]
    age_varying: bool
    overall_ae: float
    """Total deaths over total expected deaths."""
    dispersion: float
    """Pearson chi-square over residual degrees of freedom."""
    overdispersion_applied: bool
    observed_ages: tuple[int, int]
    observed_years: tuple[int, int]

    @property
    def n_cells(self) -> int:
        return self.frame.height

    def improvement_surface(
        self,
        ages: np.ndarray | None = None,
        years: np.ndarray | None = None,
        confidence_level: float = 0.95,
    ) -> MISurface:
        """``MI_x(y) = 1 - exp(eta(x, y) - eta(x, y-1))`` with a pointwise band.

        Args:
            ages: whole ages; the default is every age from the youngest to the oldest observed,
                with none left out, because a CUSTOM improvement scale refuses gaps.
            years: consecutive calendar years; the surface covers ``years[1:]``. The default is
                the observed range.
            confidence_level: two-sided level of the band.
        """
        from polaris_re.gam.effects import improvement_surface

        lo, hi = self.observed_ages
        age_grid = np.arange(lo, hi + 1) if ages is None else np.asarray(ages)
        lo, hi = self.observed_years
        year_grid = np.arange(lo, hi + 1) if years is None else np.asarray(years)
        age_grid, year_grid = age_grid.astype(np.int64), year_grid.astype(np.int64)
        if year_grid.size < 2 or np.any(np.diff(year_grid) != 1):
            raise PolarisValidationError(
                "improvement_surface needs at least two consecutive calendar years, because it "
                "reports annual steps."
            )
        surface = improvement_surface(
            self.fit, self.frame, ages=age_grid, years=year_grid[1:], level=confidence_level
        )
        return MISurface(
            ages=age_grid,
            years=year_grid[1:],
            mi_grid=surface.mi,
            mi_lower=surface.mi_lower,
            mi_upper=surface.mi_upper,
            confidence_level=confidence_level,
        )


def _smooth(column: str, k: int, frame: pl.DataFrame) -> str | None:
    """``s(column)`` with ``k`` capped, a straight line below three values, None for a constant."""
    distinct = frame[column].n_unique()
    if distinct < 2:
        return None
    k = min(k, distinct)
    return f's({column}, bs="cr", k={k})' if k >= _MIN_CR_K else column


def _interaction(k: tuple[int, int], frame: pl.DataFrame) -> str | None:
    k_age = min(k[0], frame["attained_age"].n_unique())
    k_year = min(k[1], frame["calendar_year"].n_unique())
    if min(k_age, k_year) < _MIN_CR_K:
        return None
    return f'ti(attained_age, calendar_year, bs="cr", k=c({k_age}, {k_year}))'


def _as_factor(column: pl.Series) -> pl.Series:
    """The column as an ``Enum`` in sorted order, so that ``hgam`` never reads it as a number."""
    if column.null_count():
        raise PolarisValidationError(f"factor column {column.name!r} contains nulls.")
    levels = [str(v) for v in column.unique().sort().to_list()]
    text = pl.Series(column.name, [str(v) for v in column.to_list()], dtype=pl.String)
    return text.cast(pl.Enum(levels))


def fit_improvement(
    cells: pl.DataFrame,
    *,
    basis: str = "count",
    age_varying: bool = True,
    sizes: SplineSizes | None = None,
    overdispersion: bool | None = None,
    allow_generational_base: bool = False,
) -> ImprovementFit:
    """Fit the improvement model to grouped experience cells.

    Args:
        cells: grouped cells with ``attained_age``, ``calendar_year`` (two or more), a static
            ``q_base`` (see ``attach_base_rate``) and the exposure and deaths of ``basis``.
        basis: ``"count"`` or ``"amount"``.
        age_varying: include the age by calendar-year interaction. Without it improvement is the
            same at every age.
        sizes: upper limits on each smooth.
        overdispersion: quasi-Poisson with an estimated scale. Defaults to the amount basis only.
        allow_generational_base: skip the check that ``q_base`` is static. The surface is then
            improvement beyond what the base already assumes.

    Raises:
        PolarisValidationError: the cells break the contract.
        PolarisComputationError: the fit failed or did not converge.
        ImportError: ``hgam`` is not installed; the message says how to install it.
    """
    if basis not in {"count", "amount"}:
        raise PolarisValidationError(f"basis must be 'count' or 'amount', got {basis!r}.")
    exposure, deaths = COUNT_MEASURES if basis == "count" else AMOUNT_MEASURES
    missing = {"attained_age", "calendar_year", "q_base", exposure, deaths} - set(cells.columns)
    if missing:
        raise PolarisValidationError(
            f"Grouped cells missing required columns for basis={basis!r}: {sorted(missing)}"
        )
    if cells.height == 0:
        raise PolarisValidationError("Grouped cells DataFrame is empty.")
    if cells["calendar_year"].n_unique() < 2:
        raise PolarisValidationError(
            "An improvement trend needs more than one distinct calendar_year."
        )
    q_base = cells["q_base"].cast(pl.Float64).to_numpy()
    if not np.all((q_base > 0.0) & (q_base <= 1.0)):
        raise PolarisValidationError("q_base must lie in (0, 1] for every cell.")
    if not allow_generational_base:
        assert_static_base(cells)
    expected = cells[exposure].cast(pl.Float64).to_numpy() * q_base
    if not np.all(expected > 0.0):
        raise PolarisValidationError(
            "Every cell must have positive exposure * q_base to form the offset."
        )

    factors = [f for f in CANDIDATE_FACTORS if f in cells.columns and cells[f].n_unique() > 1]
    frame = cells.with_columns(
        pl.Series(_OFFSET, np.log(expected), dtype=pl.Float64),
        *(_as_factor(cells[f]) for f in factors),
    )
    if "duration_months" in frame.columns:
        frame = frame.with_columns(duration_years=pl.col("duration_months") / 12.0)

    sizes = sizes or SplineSizes()
    terms = [
        _smooth("attained_age", sizes.age, frame),
        _smooth("calendar_year", sizes.year, frame),
        _interaction(sizes.interaction, frame) if age_varying else None,
        _smooth("duration_years", sizes.duration, frame)
        if "duration_years" in frame.columns
        else None,
        *factors,
        f"offset({_OFFSET})",
    ]
    formula = f"{deaths} ~ " + " + ".join(t for t in terms if t is not None)
    scaled = basis == "amount" if overdispersion is None else overdispersion

    from polaris_re.gam.hgam_adapter import gam

    fit = gam(formula, frame, "quasipoisson" if scaled else "poisson")
    if not fit.converged:
        raise PolarisComputationError(
            "The improvement model did not converge, so its surface is not reported."
        )

    ages, years = cells["attained_age"], cells["calendar_year"]
    return ImprovementFit(
        fit=fit,
        frame=frame,
        formula=formula,
        basis=basis,
        factors=factors,
        age_varying=age_varying,
        overall_ae=float(cells[deaths].sum() / expected.sum()),
        dispersion=float(fit.dispersion.pearson),
        overdispersion_applied=scaled,
        observed_ages=(int(ages.min()), int(ages.max())),  # type: ignore[arg-type]
        observed_years=(int(years.min()), int(years.max())),  # type: ignore[arg-type]
    )
