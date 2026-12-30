"""
experience_contract.py: the data contract the experience models share, whichever model fits.

In: the grouped cells (their key and measure columns, :func:`aggregate_seriatim`), the static base
rate :func:`attach_base_rate` puts on them, and the check that it is static
(:func:`assert_static_base`). Out: the mortality-improvement surface (:class:`MISurface`) and its
forward projection (:class:`MIProjection`), each of which emits a CUSTOM ``MortalityImprovement``.
:func:`project_to_long_term` makes the projection, for every model (ADR-277).

Nothing here fits a model. The code was moved unchanged from
:mod:`polaris_re.analytics.experience_gam` (ADR-272, slice R2-a), which re-exports its public
names, so that callers which only need the contract do not depend on the older models.
"""

from collections.abc import Callable
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np
import polars as pl

from polaris_re.assumptions.improvement import MortalityImprovement
from polaris_re.assumptions.mortality import MortalityTable
from polaris_re.core.exceptions import PolarisValidationError
from polaris_re.core.policy import Sex, SmokerStatus

__all__ = [
    "AMOUNT_MEASURES",
    "CANDIDATE_FACTORS",
    "CANONICAL_KEY_COLUMNS",
    "COUNT_MEASURES",
    "NOTABLE_VARIATION",
    "MIProjection",
    "MISurface",
    "aggregate_seriatim",
    "assert_static_base",
    "attach_base_rate",
    "project_to_long_term",
]


# --- Canonical grouped-cell contract (anchor 7) ---------------------------------

CANONICAL_KEY_COLUMNS: tuple[str, ...] = (
    "issue_age",
    "duration_months",
    "attained_age",
    "calendar_year",
    "sex",
    "smoker",
    "band",
    "product",
    "uw_class",
    "channel",
    "segment",
    "underwriting_era",
)
"""Covariate keys of the canonical grouped-cell contract. Only a subset is
required for a given study (see :class:`~polaris_re.analytics.experience_gam.ExperienceGAM`);
the rest are optional dimensions that become GAM factors when present and varying."""

COUNT_MEASURES: tuple[str, str] = ("central_exposure", "death_count")
"""By-count exposure/deaths pair — the policy-count experience basis."""

NOTABLE_VARIATION = 1.1
"""Pearson dispersion of a Poisson fit above which a reader is told: the deaths vary more than that
family allows (ADR-276)."""

AMOUNT_MEASURES: tuple[str, str] = ("amount_exposed", "death_amount")
"""By-amount exposure/deaths pair — the face-amount-weighted experience basis
(overdispersed → dispersion parameter mandatory)."""

# Factors that may enter the additive model when present with >1 level.
# ``underwriting_era`` is the Design-Anchor-3 escape hatch: a cedant with a known
# underwriting change in the experience window can expose it to attribute part of
# the calendar gradient to a secular underwriting shift rather than improvement.
CANDIDATE_FACTORS: tuple[str, ...] = (
    "sex",
    "smoker",
    "band",
    "product",
    "uw_class",
    "channel",
    "segment",
    "underwriting_era",
)


def aggregate_seriatim(
    seriatim: pl.DataFrame,
    key_columns: list[str] | None = None,
) -> pl.DataFrame:
    """
    Fold a seriatim (row-level) experience extract into the canonical grouped
    contract by summing the exposure/death measures over the covariate keys.

    Because covariates are constant within a grouped cell, the grouped
    Poisson/quasi-Poisson likelihood equals the seriatim likelihood up to a
    constant — so aggregating first yields *identical* fitted coefficients
    (anchor 7). This function is that aggregator.

    Args:
        seriatim:    Row-level DataFrame carrying at least ``attained_age`` and
                     one exposure/deaths measure pair. Measure columns present
                     from ``COUNT_MEASURES``/``AMOUNT_MEASURES`` are summed; every
                     other recognised key column is used as a grouping dimension.
        key_columns: Explicit grouping keys. If None, all present canonical key
                     columns are used.

    Returns:
        Grouped DataFrame: one row per covariate combination, with the measure
        columns summed. Sorted by the grouping keys for deterministic output.

    Raises:
        PolarisValidationError: If no measure columns are present.
    """
    present_measures = [c for c in (*COUNT_MEASURES, *AMOUNT_MEASURES) if c in seriatim.columns]
    if not present_measures:
        raise PolarisValidationError(
            "Seriatim extract has no recognised measure columns; expected at "
            f"least one of {(*COUNT_MEASURES, *AMOUNT_MEASURES)}."
        )

    if key_columns is None:
        key_columns = [c for c in CANONICAL_KEY_COLUMNS if c in seriatim.columns]
    else:
        unknown = set(key_columns) - set(seriatim.columns)
        if unknown:
            raise PolarisValidationError(f"key_columns not found in data: {unknown}")

    if not key_columns:
        raise PolarisValidationError("No grouping key columns present in seriatim extract.")

    grouped = seriatim.group_by(key_columns).agg(
        [pl.col(m).sum().alias(m) for m in present_measures]
    )
    return grouped.sort(key_columns)


def _annual_base_rate(
    table: MortalityTable,
    attained_ages: np.ndarray,
    sex: Sex,
    smoker: SmokerStatus,
    duration_months: np.ndarray,
) -> np.ndarray:
    """
    Annual static-base q_base(x, d) for a block of cells sharing (sex, smoker).

    ``MortalityTable.get_qx_vector`` returns *monthly* rates under a constant-force
    assumption; ``q_annual = 1 - (1 - q_monthly)**12`` inverts that exactly, so the
    result is the table's annual select-and-ultimate rate with no interpolation
    loss.
    """
    q_monthly = table.get_qx_vector(
        ages=attained_ages.astype(np.int32),
        sex=sex,
        smoker_status=smoker,
        durations=duration_months.astype(np.int32),
    )
    q_annual = 1.0 - np.power(1.0 - q_monthly, 12.0)
    return q_annual.astype(np.float64)


def attach_base_rate(
    cells: pl.DataFrame,
    table: MortalityTable,
    *,
    default_smoker: SmokerStatus = SmokerStatus.UNKNOWN,
    column: str = "q_base",
) -> pl.DataFrame:
    """
    Attach the static select-and-ultimate annual base rate ``q_base`` to each
    grouped cell using ``table.get_qx_vector`` (anchor 1).

    The lookup requires a single (sex, smoker) per call, so this loops over the
    distinct (sex, smoker) combinations present in the cells — a handful of
    categories, never a per-policy loop.

    Args:
        cells:          Grouped cells with ``attained_age`` and, if the table is
                        select, ``duration_months`` (defaults to ultimate/0 when
                        absent). Optional ``sex``/``smoker`` columns select the
                        table; missing sex defaults to male, missing smoker to
                        ``default_smoker``.
        table:          A static (single-reference-year) mortality table.
        default_smoker: Smoker status used when the cells carry no ``smoker`` col.
        column:         Output column name for the base rate.

    Returns:
        The cells with an added ``q_base`` float64 column in (0, 1].

    Raises:
        PolarisValidationError: If ``attained_age`` is missing.
    """
    if "attained_age" not in cells.columns:
        raise PolarisValidationError("attach_base_rate requires an 'attained_age' column.")

    n = cells.height
    ages = cells["attained_age"].to_numpy().astype(np.int32)
    if "duration_months" in cells.columns:
        dur = cells["duration_months"].to_numpy().astype(np.int32)
    else:
        dur = np.zeros(n, dtype=np.int32)

    if "sex" in cells.columns:
        sex_raw = cells["sex"].to_numpy()
    else:
        sex_raw = np.full(n, Sex.MALE.value, dtype=object)
    if "smoker" in cells.columns:
        smk_raw = cells["smoker"].to_numpy()
    else:
        smk_raw = np.full(n, default_smoker.value, dtype=object)

    q_base = np.zeros(n, dtype=np.float64)
    # Iterate over the distinct (sex, smoker) label pairs — small cardinality.
    combos = {(str(s), str(k)) for s, k in zip(sex_raw, smk_raw, strict=True)}
    for sex_label, smk_label in combos:
        mask = np.array(
            [
                str(s) == sex_label and str(k) == smk_label
                for s, k in zip(sex_raw, smk_raw, strict=True)
            ],
            dtype=bool,
        )
        sex_enum = Sex(sex_label)
        smoker_enum = SmokerStatus(smk_label)
        q_base[mask] = _annual_base_rate(table, ages[mask], sex_enum, smoker_enum, dur[mask])

    return cells.with_columns(pl.Series(column, q_base, dtype=pl.Float64))


# --- Static-base guard (anchor 1) -------------------------------------------------

# Columns that determine the *static* select-and-ultimate base rate q_base(x, d).
# The generational-base guard groups by these: within an otherwise-identical cell,
# a static base is constant across calendar years, a generational one is not.
_QBASE_DETERMINANTS: tuple[str, ...] = ("attained_age", "duration_months", "sex", "smoker")


def assert_static_base(cells: pl.DataFrame, tol: float = 1e-9) -> None:
    """
    Guard: verify the ``q_base`` offset is a *static* single-reference-year table,
    not a generational/projected one (Design Anchor 1).

    Groups cells by the base-rate determinants (attained age, duration, sex,
    smoker) and checks that ``q_base`` is constant across calendar years within
    each group. A generational base varies with calendar year for a fixed
    (age, duration, sex, smoker), which would make the fitted calendar gradient
    *residual-vs-assumed* improvement rather than the improvement itself.

    Raises:
        PolarisValidationError: If any group's ``q_base`` spread exceeds ``tol``,
            or if there is no calendar variation to test the guard against.
    """
    determinants = [c for c in _QBASE_DETERMINANTS if c in cells.columns]
    if "calendar_year" not in cells.columns:
        raise PolarisValidationError("TensorMIModel requires a 'calendar_year' column.")
    if not determinants:
        # Nothing to group on — cannot verify staticness; treat as a contract error.
        raise PolarisValidationError(
            "Cannot verify a static base offset without at least an 'attained_age' column."
        )
    spread = (
        cells.group_by(determinants)
        .agg(
            (pl.col("q_base").max() - pl.col("q_base").min()).alias("_spread"),
            pl.col("calendar_year").n_unique().alias("_n_years"),
        )
        .filter(pl.col("_n_years") > 1)
    )
    if spread.height == 0:
        raise PolarisValidationError(
            "No (age, duration, sex, smoker) cell spans multiple calendar years, so the "
            "static-base guard cannot run and the calendar/improvement trend is not "
            "identifiable. Supply experience covering >1 calendar year per covariate cell."
        )
    max_spread = float(spread["_spread"].max())
    if max_spread > tol:
        raise PolarisValidationError(
            f"q_base varies by up to {max_spread:.3g} across calendar years within a fixed "
            "(age, duration, sex, smoker) cell — the base offset looks generational, not "
            "static. Fit the MI surface against a single-reference-year base table (Anchor 1), "
            "or pass allow_generational_base=True to override (the fitted trend will then be "
            "residual-vs-assumed improvement, not improvement)."
        )


# --- Mortality-improvement surface and projection ---------------------------------


@dataclass(frozen=True)
class MISurface:
    """
    A fitted mortality-improvement surface: the annual improvement rate
    ``MI_x(y)`` over an age x calendar-year grid, with a pointwise confidence band.

    ``MI_x(y) = 1 - exp[te(x, y) - te(x, y-1)]`` is the fraction by which the
    A/E-implied mortality at attained age ``x`` falls going from calendar year
    ``y-1`` to ``y`` (positive = improving/declining mortality). Each ``years[j]``
    is the *end* year of an annual step, so ``mi_grid`` has one fewer column than
    the calendar range spanned. This plugs into
    ``MortalityImprovement.apply_improvement`` as ``q(Y) = q(base) * Π (1 - MI)``
    (the ``MortalityImprovement``-compatible export lands in Slice 2b/2c).
    """

    ages: np.ndarray
    """Attained ages of the surface rows, shape (A,), int."""

    years: np.ndarray
    """End year of each annual improvement step, shape (Y,), int."""

    mi_grid: np.ndarray
    """Annual improvement rate ``MI_x(y)``, shape (A, Y), float64."""

    mi_lower: np.ndarray
    """Lower confidence bound on ``MI_x(y)``, shape (A, Y), float64."""

    mi_upper: np.ndarray
    """Upper confidence bound on ``MI_x(y)``, shape (A, Y), float64."""

    confidence_level: float
    """Two-sided confidence level of the band (e.g. 0.95)."""

    def to_frame(self) -> pl.DataFrame:
        """Long-format DataFrame with columns ``[attained_age, calendar_year,
        mi, mi_lower, mi_upper]`` — one row per (age, step-end-year)."""
        a = np.repeat(self.ages, len(self.years))
        y = np.tile(self.years, len(self.ages))
        return pl.DataFrame(
            {
                "attained_age": a.astype(np.int64),
                "calendar_year": y.astype(np.int64),
                "mi": self.mi_grid.reshape(-1).astype(np.float64),
                "mi_lower": self.mi_lower.reshape(-1).astype(np.float64),
                "mi_upper": self.mi_upper.reshape(-1).astype(np.float64),
            }
        )

    def to_mortality_improvement(self, ultimate_rate: float = 0.0) -> MortalityImprovement:
        """
        Emit a ``MortalityImprovement`` (CUSTOM scale) from this fitted surface.

        The point-estimate ``mi_grid`` becomes the annual improvement grid; the base
        year is ``years[0] - 1`` (the anchor whose mortality the surface improves
        forward). Step-end years beyond the surface window use ``ultimate_rate``
        (default 0.0 — no assumed improvement outside the observed window). Bands are
        not carried into the deterministic improvement scale.
        """
        return MortalityImprovement.from_grid(
            ages=self.ages,
            years=self.years,
            mi_grid=self.mi_grid,
            ultimate_rate=ultimate_rate,
        )


@dataclass(frozen=True)
class MIProjection:
    """
    A **forward-projected** mortality-improvement surface: the annual improvement
    rate ``MI_x(y)`` for calendar years *beyond* the experience window, with a
    posterior credible band.

    Produced by
    :meth:`~polaris_re.analytics.experience_gam.BayesianMISurfaceResult.project_improvement`.
    Each column ``years[k]`` is a future calendar year (strictly after the last observed year);
    ``mi_grid[:, k]`` is the projected annual improvement at that year. The
    projection is **CMI/MP-style mean-reverting**: each age's improvement starts at
    its last fitted rate ``initial_mi`` and converges over ``convergence_period``
    years to the settable ``long_term_rate`` (the locked default per
    docs/PLAN_experience_gam.md — "Matern HSGP mean-reverting to a settable
    long-term rate"). Because the long-term rate is a deterministic assumption, the
    credible band is widest at the join (where it equals the in-window surface
    band) and narrows to zero as the improvement converges to ``long_term_rate``.

    The cumulative product ``Π (1 - MI_x(y))`` (see :meth:`cumulative_factor`) is
    the projected mortality multiplier relative to the last observed year — exactly
    what the Slice-2c ``MortalityImprovement`` custom-scale emission consumes.
    """

    ages: np.ndarray
    """Attained ages of the projected rows, shape (A,), int."""

    years: np.ndarray
    """Projected calendar years (strictly after ``last_observed_year``), shape
    (K,), int."""

    mi_grid: np.ndarray
    """Projected annual improvement rate ``MI_x(y)``, shape (A, K), float64."""

    mi_lower: np.ndarray
    """Lower credible bound on the projected ``MI_x(y)``, shape (A, K), float64."""

    mi_upper: np.ndarray
    """Upper credible bound on the projected ``MI_x(y)``, shape (A, K), float64."""

    confidence_level: float
    """Two-sided posterior credible level of the band (e.g. 0.95)."""

    long_term_rate: float
    """The settable long-term annual improvement rate the projection reverts to."""

    convergence_period: int
    """Years over which each age's improvement converges from ``initial_mi`` to
    ``long_term_rate`` (improvement equals ``long_term_rate`` at and beyond it)."""

    method: str
    """Convergence shape: ``'cosine'`` (CMI-style), ``'linear'`` (RW-style linear
    taper), or ``'immediate'`` (jump straight to the long-term rate)."""

    last_observed_year: int
    """Final calendar year of the fitted experience window (the projection anchor)."""

    initial_mi: np.ndarray
    """Per-age fitted annual improvement at ``last_observed_year`` — the anchor the
    projection converges from, shape (A,), float64."""

    def to_frame(self) -> pl.DataFrame:
        """Long-format DataFrame with columns ``[attained_age, calendar_year, mi,
        mi_lower, mi_upper]`` — one row per (age, projected-year)."""
        a = np.repeat(self.ages, len(self.years))
        y = np.tile(self.years, len(self.ages))
        return pl.DataFrame(
            {
                "attained_age": a.astype(np.int64),
                "calendar_year": y.astype(np.int64),
                "mi": self.mi_grid.reshape(-1).astype(np.float64),
                "mi_lower": self.mi_lower.reshape(-1).astype(np.float64),
                "mi_upper": self.mi_upper.reshape(-1).astype(np.float64),
            }
        )

    def cumulative_factor(self) -> np.ndarray:
        """
        Cumulative mortality multiplier ``Π_{j<=k} (1 - MI_x(year_j))`` relative to
        the last observed year, shape (A, K), float64.

        Column ``k`` is the factor by which the base-year mortality is scaled at
        ``years[k]`` — i.e. ``q(year_k) = q(last_observed_year) * factor[:, k]``.
        This is the quantity :meth:`MortalityImprovement.apply_improvement`
        accumulates (``q(Y) = q(base) * Π (1 - MI)``); the Slice-2c custom-scale
        emission reads it directly.
        """
        return np.cumprod(1.0 - self.mi_grid, axis=1).astype(np.float64)

    def to_mortality_improvement(self, ultimate_rate: float | None = None) -> MortalityImprovement:
        """
        Emit a ``MortalityImprovement`` (CUSTOM scale) from this forward projection.

        The projected ``mi_grid`` becomes the annual improvement grid; the base year
        is ``last_observed_year`` (``years[0] - 1``), so the emitted scale improves
        the last-observed-year mortality forward through the projection horizon. For
        step-end years beyond the horizon, ``ultimate_rate`` applies — it defaults to
        ``long_term_rate`` (the rate the projection mean-reverts to), so pricing past
        the horizon continues the deterministic long-term assumption rather than
        snapping to zero improvement. Pass ``ultimate_rate=0.0`` to stop improvement
        at the horizon instead. The credible band is not carried into the scale.

        The result satisfies ``apply_improvement(q, ages, years[k]) ==
        q * cumulative_factor()[:, k]`` on the projected ages/years (the CUSTOM scale
        reproduces :meth:`cumulative_factor` exactly).
        """
        rate = self.long_term_rate if ultimate_rate is None else ultimate_rate
        return MortalityImprovement.from_grid(
            ages=self.ages,
            years=self.years,
            mi_grid=self.mi_grid,
            ultimate_rate=rate,
        )


_TAPERS: dict[str, Callable[[np.ndarray], np.ndarray]] = {
    "cosine": lambda x: 0.5 * (1.0 + np.cos(np.pi * x)),  # the CMI's shape
    "linear": lambda x: 1.0 - x,
    "immediate": np.zeros_like,
}
"""Weight on the starting rate after a share ``x`` of the convergence period."""


def project_to_long_term(
    ages: np.ndarray,
    last_observed_year: int,
    initial_mi: np.ndarray,
    initial_se: np.ndarray,
    *,
    horizon_years: int,
    long_term_rate: float,
    convergence_period: int = 20,
    method: str = "cosine",
    confidence_level: float = 0.95,
) -> MIProjection:
    """Take annual improvement from ``initial_mi`` to a long-term rate, year by year.

    ``MI_x(last_observed_year + k) = long_term_rate + w_k * (initial_mi(x) - long_term_rate)``,
    with ``w_k`` falling from about 1 to 0 over ``convergence_period`` years. The band is
    ``w_k * z * initial_se``: it carries the uncertainty of the starting rate only, and closes at
    the long-term rate, which is an assumption and not an estimate. It does not depend on how the
    starting rate was fitted (ADR-272), so every model that projects calls it.

    Raises:
        PolarisValidationError: a horizon or period below 1, an unknown ``method``, or a long-term
            rate of 1 or more.
    """
    if horizon_years < 1 or convergence_period < 1:
        raise PolarisValidationError("horizon_years and convergence_period must be >= 1.")
    if method not in _TAPERS:
        raise PolarisValidationError(f"method must be one of {sorted(_TAPERS)}, got {method!r}.")
    if long_term_rate >= 1.0:
        raise PolarisValidationError("long_term_rate is an annual fraction and must be < 1.")
    if not 0.0 < confidence_level < 1.0:
        raise PolarisValidationError("confidence_level must be between 0 and 1.")
    steps = np.arange(1, horizon_years + 1, dtype=np.int64)
    weight = _TAPERS[method](np.minimum(steps / convergence_period, 1.0))
    grid = long_term_rate + np.outer(initial_mi - long_term_rate, weight)
    half = NormalDist().inv_cdf(0.5 + confidence_level / 2.0) * np.outer(initial_se, weight)
    return MIProjection(
        ages=np.asarray(ages).astype(np.int64),
        years=last_observed_year + steps,
        mi_grid=grid,
        mi_lower=grid - half,
        mi_upper=grid + half,
        confidence_level=confidence_level,
        long_term_rate=float(long_term_rate),
        convergence_period=int(convergence_period),
        method=method,
        last_observed_year=int(last_observed_year),
        initial_mi=np.asarray(initial_mi, dtype=np.float64),
    )
