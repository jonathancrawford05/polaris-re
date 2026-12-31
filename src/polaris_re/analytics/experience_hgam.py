"""
experience_hgam.py: the experience models fitted with the published ``hgam`` package (ADR-272).

:func:`fit_effects` replaces ``ExperienceGAM``: actual over expected deaths by feature. It fits

    deaths ~ s(attained_age) + s(duration_years) + factors + offset(log(exposure * q_base))

:func:`fit_improvement` replaces ``TensorMIModel``: grouped cells in, an
:class:`~polaris_re.analytics.experience_contract.MISurface` out. It adds
``s(calendar_year) + ti(attained_age, calendar_year)``, and a random effect for each year. In a bad
year deaths rise at every age at once, and without that term the model reads it as a change in the
trend (ADR-278). The effect also changes in a straight line with age, so old ages can be hit
harder (ADR-279). The improvement it reports is the underlying one: the year effects are left out.

Both fit by REML through :mod:`polaris_re.gam.hgam_adapter`. The spline sizes ``k`` are upper
limits: the penalty decides how much of them is used, where the older models' ``df`` was used in
full.

They keep the checks the older models made and ``hgam`` does not: positive expected deaths in
every cell, a static base where a trend is read, an error when the fit has not converged, and
every candidate factor treated as categorical, even one stored as numbers.

``hgam`` is an optional extra (GPL-2.0-or-later). It is imported on the first fit, so this module
can be imported without it.
"""

from dataclasses import dataclass, field
from statistics import NormalDist
from typing import TYPE_CHECKING

import numpy as np
import polars as pl

from polaris_re.analytics.experience_contract import (
    AMOUNT_MEASURES,
    CANDIDATE_FACTORS,
    COUNT_MEASURES,
    MIProjection,
    MISurface,
    assert_static_base,
    project_to_long_term,
)
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError

if TYPE_CHECKING:
    from polaris_re.gam.effects import ImprovementSurface
    from polaris_re.gam.fit_report import SaturatedTerm
    from polaris_re.gam.hgam_adapter import GamFit

__all__ = [
    "EffectsFit",
    "ImprovementFit",
    "SplineSizes",
    "age_slope",
    "fit_effects",
    "fit_improvement",
    "year_factor",
]

_OFFSET = "log_expected"
_MIN_CR_K = 3
"""The smallest ``k`` of a cubic regression spline."""
YEAR_EFFECT = "s(year_effect)"
"""Label of the random effect for the calendar year."""
YEAR_EFFECT_SLOPE = "s(year_effect):age_slope"
"""Label of its change with age, per 10 years of age."""
MIN_YEARS_FOR_EFFECT = 3
"""A straight line fits two years exactly, so nothing is left to tell a bad year by."""


@dataclass(frozen=True)
class SplineSizes:
    """Upper limits on the flexibility of each smooth (``mgcv``'s ``k``).

    Each is capped at the number of distinct values in the cells, which is all a spline can use.
    The defaults for age, year and their interaction are the maintainer's choice from the
    measurement in ADR-273, and the one for duration follows the rule of ADR-274.
    """

    age: int = 20
    year: int = 7
    interaction: tuple[int, int] = (12, 7)
    """Age and calendar-year margins of ``ti(attained_age, calendar_year)``."""
    duration: int = 10

    @classmethod
    def limited(
        cls, *, age: int | None = None, year: int | None = None, duration: int | None = None
    ) -> "SplineSizes":
        """The defaults with some limits replaced. A smaller age or year limit also holds for that
        margin of the interaction, or it would not limit the surface.

        Raises:
            PolarisValidationError: a limit is below 3, the least that a spline can use.
        """
        given = {"age": age, "year": year, "duration": duration}
        small = [name for name, k in given.items() if k is not None and k < _MIN_CR_K]
        if small:
            raise PolarisValidationError(
                f"The limit on {' and '.join(small)} must be {_MIN_CR_K} or more."
            )
        d = cls()
        # None is left, and no 0, so ``or`` picks a default only where no limit was given.
        age, year = age or d.age, year or d.year
        margins = (min(d.interaction[0], age), min(d.interaction[1], year))
        return cls(age, year, margins, duration or d.duration)


@dataclass(frozen=True)
class _Fitted:
    """What both models report about a fit."""

    fit: "GamFit" = field(repr=False)
    frame: pl.DataFrame = field(repr=False)
    """The cells as fitted, with ``log_expected``, ``duration_years`` and text factors."""
    formula: str
    basis: str
    factors: list[str]
    overall_ae: float
    """Total deaths over total expected deaths."""
    dispersion: float
    """Pearson chi-square over residual degrees of freedom."""
    overdispersion_applied: bool

    @property
    def n_cells(self) -> int:
        return self.frame.height

    def smooth_use(self) -> "list[SaturatedTerm]":
        """Degrees of freedom each smooth used, of those its limit allows."""
        from polaris_re.gam.fit_report import term_saturation

        return term_saturation(self.fit)


@dataclass(frozen=True)
class EffectsFit(_Fitted):
    """A fitted A/E model. Read it with :meth:`all_effects`."""

    reference: dict[str, float | str]
    """Where the other features are held when one is varied: the median of a number, the level
    with the most cells of a factor. Between levels with equally many, the first in sorted order,
    so that the same cells always give the same effects."""

    @property
    def smooth_features(self) -> list[str]:
        return [name for name in self.reference if name not in self.factors]

    def _design(self, change: dict[str, pl.Series], n: int) -> np.ndarray:
        """Design rows at the reference, with the columns in ``change`` replaced. No offset."""
        from polaris_re.gam.hgam_adapter import predict_design

        columns = {
            name: pl.Series(
                name,
                [value] * n,
                dtype=self.frame.schema[name] if name in self.factors else pl.Float64,
            )
            for name, value in self.reference.items()
        }
        columns[_OFFSET] = pl.Series(_OFFSET, np.zeros(n, dtype=np.float64))
        encoded = self.fit.encode(pl.DataFrame({**columns, **change}))
        return np.asarray(
            predict_design(self.fit.model, self.fit.term_states, encoded), dtype=np.float64
        )

    def _rows(
        self,
        feature: str,
        kind: str,
        labels: list[str],
        values: list[float] | None,
        design: np.ndarray,
        level: float,
    ) -> pl.DataFrame:
        eta = design @ self.fit.coef_full
        variance = np.einsum("ij,jk,ik->i", design, self.fit.vcov(), design)
        half = NormalDist().inv_cdf(0.5 + level / 2.0) * np.sqrt(np.clip(variance, 0.0, None))
        n = len(labels)
        return pl.DataFrame(
            {
                "feature": [feature] * n,
                "term_type": [kind] * n,
                "x": labels,
                "x_value": pl.Series(values or [None] * n, dtype=pl.Float64),
                "multiplier": np.exp(eta),
                "lower": np.exp(eta - half),
                "upper": np.exp(eta + half),
            }
        )

    def all_effects(self, *, grid_points: int = 50, confidence_level: float = 0.95) -> pl.DataFrame:
        """Every feature's effect as one long table, in the layout ``ExperienceGAM`` used.

        A smooth feature gives the A/E multiplier at ``grid_points`` values across its observed
        range, with the other features at :attr:`reference`, so the overall level is included. A
        factor gives each level's multiplier relative to its reference level, which is exactly 1.

        Returns:
            Columns ``feature, term_type, x, x_value, multiplier, lower, upper``.
        """
        if not 0.0 < confidence_level < 1.0:
            raise PolarisValidationError("confidence_level must be between 0 and 1.")
        tables = []
        for name in self.smooth_features:
            column = self.frame[name]
            grid = np.linspace(float(column.min()), float(column.max()), grid_points)  # type: ignore[arg-type]
            design = self._design({name: pl.Series(name, grid)}, grid_points)
            labels = [f"{x:g}" for x in grid]
            tables.append(
                self._rows(name, "smooth", labels, grid.tolist(), design, confidence_level)
            )
        for name in self.factors:
            dtype = self.frame.schema[name]
            levels = list(self.fit.factor_levels[name])
            design = self._design({name: pl.Series(name, levels, dtype=dtype)}, len(levels))
            contrast = design - self._design({}, 1)
            tables.append(self._rows(name, "factor", levels, None, contrast, confidence_level))
        return pl.concat(tables)


@dataclass(frozen=True)
class ImprovementFit(_Fitted):
    """A fitted improvement model. Read it with :meth:`improvement_surface`."""

    age_varying: bool
    observed_ages: tuple[int, int]
    observed_years: tuple[int, int]
    year_effect: bool
    """Whether the model has a random effect for the year, which the surface leaves out."""

    year_effect_centre: float | None
    """The average age at death, where the two parts of a year's effect meet. None when the effect
    is the same at all ages."""

    def year_effects(self, age: float | None = None) -> dict[int, float]:
        """The effect of each year on log deaths at ``age``, by default at the average age at
        death: +0.01 is a year 1% worse than the trend. Shrunk towards 0, as random effects are.
        Empty without the term. Outside ``observed_ages`` it only extends the straight line."""
        if not self.year_effect:
            return {}
        years = self.frame["year_effect"].dtype.categories.to_list()  # type: ignore[attr-defined]
        effects = self._coefficients(YEAR_EFFECT)
        if self.year_effect_centre is not None and age is not None:
            tilt = self._coefficients(YEAR_EFFECT_SLOPE)
            effects = effects + (age - self.year_effect_centre) / 10.0 * tilt
        return {int(y): float(e) for y, e in zip(years, effects, strict=True)}

    def _coefficients(self, label: str) -> np.ndarray:
        block = next(b for b in self.fit.design["term_blocks"] if b["label"] == label)
        coefficients: np.ndarray = self.fit.coef_full
        return coefficients[block["start"] : block["end"]]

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
        return _as_mi_surface(self._surface(ages, years, confidence_level))

    def improvement_between(
        self, start_year: int, end_year: int, ages: np.ndarray, confidence_level: float = 0.95
    ) -> MISurface:
        """Total improvement from ``start_year`` to ``end_year`` as one step, so the band is the
        delta-method band of the whole window. ``years`` holds ``end_year`` alone."""
        if end_year <= start_year:
            raise PolarisValidationError("improvement_between needs start_year < end_year.")
        from polaris_re.gam.effects import improvement_surface

        surface = improvement_surface(
            self.fit,
            self.frame,
            ages=np.asarray(ages),
            years=np.array([end_year]),
            step=float(end_year - start_year),
            level=confidence_level,
        )
        return _as_mi_surface(surface)

    def project_improvement(
        self,
        horizon_years: int,
        long_term_rate: float,
        *,
        ages: np.ndarray | None = None,
        convergence_period: int = 20,
        method: str = "cosine",
        confidence_level: float = 0.95,
    ) -> MIProjection:
        """Project each age's improvement from its last observed step to ``long_term_rate``.

        See :func:`project_to_long_term`, which this calls with the last annual step of
        :meth:`improvement_surface` and its standard error.
        """
        last = self.observed_years[1]
        step = self._surface(ages, np.array([last - 1, last]), confidence_level)
        return project_to_long_term(
            step.ages,
            last,
            step.mi[:, 0],
            step.mi_se[:, 0],
            horizon_years=horizon_years,
            long_term_rate=long_term_rate,
            convergence_period=convergence_period,
            method=method,
            confidence_level=confidence_level,
        )

    def _surface(
        self, ages: np.ndarray | None, years: np.ndarray | None, level: float
    ) -> "ImprovementSurface":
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
        return improvement_surface(
            self.fit, self.frame, ages=age_grid, years=year_grid[1:], level=level
        )


def _as_mi_surface(surface: "ImprovementSurface") -> MISurface:
    return MISurface(
        ages=surface.ages.astype(np.int64),
        years=surface.years.astype(np.int64),
        mi_grid=surface.mi,
        mi_lower=surface.mi_lower,
        mi_upper=surface.mi_upper,
        confidence_level=surface.level,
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


def year_factor(years: pl.Series) -> pl.Series:
    """``year_effect``: the calendar year as a category, for ``s(year_effect, bs="re")``."""
    return _as_factor(years).alias("year_effect")


def age_slope(ages: pl.Series, deaths: pl.Series) -> tuple[pl.Series, float]:
    """``age_slope``, tens of years from the average age at death, and that age.

    Centred where the deaths are, so that the two parts of a year's effect are close to
    independent, as the model takes them to be (ADR-279)."""
    age = ages.cast(pl.Float64)
    centre = float((age * deaths).sum()) / float(deaths.sum())
    return ((age - centre) / 10.0).alias("age_slope"), centre


def _checked_cells(cells: pl.DataFrame, basis: str, required: set[str]) -> tuple[str, np.ndarray]:
    """The deaths column of ``basis`` and each cell's expected deaths, or an error."""
    if basis not in {"count", "amount"}:
        raise PolarisValidationError(f"basis must be 'count' or 'amount', got {basis!r}.")
    exposure, deaths = COUNT_MEASURES if basis == "count" else AMOUNT_MEASURES
    missing = {"attained_age", "q_base", exposure, deaths, *required} - set(cells.columns)
    if missing:
        raise PolarisValidationError(
            f"Grouped cells missing required columns for basis={basis!r}: {sorted(missing)}"
        )
    if cells.height == 0:
        raise PolarisValidationError("Grouped cells DataFrame is empty.")
    q_base = cells["q_base"].cast(pl.Float64).to_numpy()
    if not np.all((q_base > 0.0) & (q_base <= 1.0)):
        raise PolarisValidationError("q_base must lie in (0, 1] for every cell.")
    expected = cells[exposure].cast(pl.Float64).to_numpy() * q_base
    if not np.all(expected > 0.0):
        raise PolarisValidationError(
            "Every cell must have positive exposure * q_base to form the offset."
        )
    return deaths, expected


def _model_frame(cells: pl.DataFrame, expected: np.ndarray) -> tuple[pl.DataFrame, list[str]]:
    """The cells with the offset, duration in years and text factors, and the active factors."""
    factors = [f for f in CANDIDATE_FACTORS if f in cells.columns and cells[f].n_unique() > 1]
    frame = cells.with_columns(
        pl.Series(_OFFSET, np.log(expected), dtype=pl.Float64),
        *(_as_factor(cells[f]) for f in factors),
    )
    if "duration_months" in frame.columns:
        frame = frame.with_columns(duration_years=pl.col("duration_months") / 12.0)
    return frame, factors


def _duration(k: int, frame: pl.DataFrame) -> str | None:
    return _smooth("duration_years", k, frame) if "duration_years" in frame.columns else None


def _fit(
    formula: str, frame: pl.DataFrame, basis: str, overdispersion: bool | None
) -> tuple["GamFit", bool]:
    """The fit, and whether its scale was estimated.

    Undecided on the count basis, the deaths decide: the scale is estimated when a Poisson fit
    leaves a dispersion above 1. Real experience does. Read as Poisson it is smoothed too little,
    because the penalty takes the extra variation for signal. Below 1 the estimate is noise from
    sparse cells, since counts of deaths do not vary less than Poisson (ADR-275, amendment 1).
    """
    if overdispersion is None and basis == "count":
        fit = _fit_family(formula, frame, "poisson")
        if fit.dispersion.pearson <= 1.0:
            return fit, False
        overdispersion = True
    scaled = overdispersion is not False
    return _fit_family(formula, frame, "quasipoisson" if scaled else "poisson"), scaled


def _fit_family(formula: str, frame: pl.DataFrame, family: str) -> "GamFit":
    from polaris_re.gam.hgam_adapter import gam

    fit = gam(formula, frame, family)
    if not fit.converged:
        raise PolarisComputationError("The model did not converge, so its results are not shown.")
    return fit


def _formula(deaths: str, terms: list[str | None]) -> str:
    return f"{deaths} ~ " + " + ".join(t for t in [*terms, f"offset({_OFFSET})"] if t is not None)


def _reference(
    frame: pl.DataFrame, smooths: list[str], factors: list[str]
) -> dict[str, float | str]:
    out: dict[str, float | str] = {
        name: float(np.median(frame[name].cast(pl.Float64).to_numpy())) for name in smooths
    }
    for name in factors:
        levels = frame.schema[name].categories.to_list()  # type: ignore[attr-defined]
        cells = dict(frame[name].cast(pl.String).value_counts().iter_rows())
        out[name] = max(levels, key=lambda level: cells[level])  # the first of equals
    return out


def fit_effects(
    cells: pl.DataFrame,
    *,
    basis: str = "count",
    sizes: SplineSizes | None = None,
    overdispersion: bool | None = None,
) -> EffectsFit:
    """Fit actual over expected deaths by attained age, duration and every factor present.

    Args:
        cells: grouped cells with ``attained_age``, ``q_base`` (see ``attach_base_rate``) and the
            exposure and deaths of ``basis``. ``duration_months`` and the candidate factors are
            used when they are present and vary.
        basis: ``"count"`` or ``"amount"``.
        sizes: upper limits on each smooth. Only ``age`` and ``duration`` are read.
        overdispersion: True estimates the scale (quasi-Poisson), False fits Poisson. The default
            estimates it for amounts, and for counts when their dispersion is above 1.

    Raises:
        PolarisValidationError: the cells break the contract.
        PolarisComputationError: the fit failed or did not converge.
        ImportError: ``hgam`` is not installed; the message says how to install it.
    """
    deaths, expected = _checked_cells(cells, basis, set())
    frame, factors = _model_frame(cells, expected)
    sizes = sizes or SplineSizes()
    smooths = {
        "attained_age": _smooth("attained_age", sizes.age, frame),
        "duration_years": _duration(sizes.duration, frame),
    }
    formula = _formula(deaths, [*smooths.values(), *factors])
    fit, scaled = _fit(formula, frame, basis, overdispersion)
    return EffectsFit(
        fit=fit,
        frame=frame,
        formula=formula,
        basis=basis,
        factors=factors,
        overall_ae=float(cells[deaths].sum() / expected.sum()),
        dispersion=float(fit.dispersion.pearson),
        overdispersion_applied=scaled,
        reference=_reference(frame, [k for k, v in smooths.items() if v is not None], factors),
    )


def fit_improvement(
    cells: pl.DataFrame,
    *,
    basis: str = "count",
    age_varying: bool = True,
    sizes: SplineSizes | None = None,
    overdispersion: bool | None = None,
    year_effect: bool = True,
    year_effect_by_age: bool = True,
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
        overdispersion: True estimates the scale (quasi-Poisson), False fits Poisson. The default
            estimates it for amounts, and for counts when their dispersion is above 1.
        year_effect: give each calendar year a random effect on the deaths of all ages, so that a
            good or bad year is not read as a change in the trend. Left out below three years.
        year_effect_by_age: let that effect change in a straight line with age. Only with the age
            by calendar-year interaction, which needs three ages.
        allow_generational_base: skip the check that ``q_base`` is static. The surface is then
            improvement beyond what the base already assumes.

    Raises:
        PolarisValidationError: the cells break the contract.
        PolarisComputationError: the fit failed or did not converge.
        ImportError: ``hgam`` is not installed; the message says how to install it.
    """
    deaths, expected = _checked_cells(cells, basis, {"calendar_year"})
    n_years = cells["calendar_year"].n_unique()
    if n_years < 2:
        raise PolarisValidationError(
            "An improvement trend needs more than one distinct calendar_year."
        )
    if not cells[deaths].sum() > 0:
        raise PolarisValidationError("The cells hold no deaths, so there is no trend to fit.")
    if not allow_generational_base:
        assert_static_base(cells)
    frame, factors = _model_frame(cells, expected)
    year_effect = year_effect and n_years >= MIN_YEARS_FOR_EFFECT
    if year_effect:
        # The same at both ends of a contrast, so it drops out of the improvement.
        frame = frame.with_columns(year_factor(cells["calendar_year"]))
    sizes = sizes or SplineSizes()
    interaction = _interaction(sizes.interaction, frame) if age_varying else None
    centre = None
    if year_effect and year_effect_by_age and interaction is not None:
        slope, centre = age_slope(cells["attained_age"], cells[deaths])
        frame = frame.with_columns(slope)
    formula = _formula(
        deaths,
        [
            _smooth("attained_age", sizes.age, frame),
            _smooth("calendar_year", sizes.year, frame),
            interaction,
            _duration(sizes.duration, frame),
            *factors,
            's(year_effect, bs="re")' if year_effect else None,
            's(year_effect, bs="re", by=age_slope)' if centre is not None else None,
        ],
    )
    fit, scaled = _fit(formula, frame, basis, overdispersion)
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
        year_effect=year_effect,
        year_effect_centre=centre,
    )
