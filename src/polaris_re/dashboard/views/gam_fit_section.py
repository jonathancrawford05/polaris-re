"""GAM (HGAM fitter) section of the experience-improvement page — dashboard slice D1.

Read-only (``docs/PLAN_gam_dashboard.md`` §3): fits the published ``hgam`` package (through
``polaris_re.gam.hgam_adapter``) on the data the user loaded and shows the fit. Nothing here
feeds pricing. Every number shown is ``hgam``'s (verified against ``mgcv`` in its own
repository); what this section adds, the pre-run cost estimate and the effect profiles, is
MEASUREMENT (own criterion), not parity. ``hgam`` is an optional extra: the page checks for it
before importing this module.
Every figure is labelled with its engine.
"""

import io
import warnings
from collections.abc import MutableMapping
from dataclasses import dataclass
from typing import cast

import matplotlib.pyplot as plt  # type: ignore[import-untyped]
import numpy as np
import polars as pl
import streamlit as st  # type: ignore[import-untyped]

from polaris_re.analytics.experience_contract import (
    AMOUNT_MEASURES,
    COUNT_MEASURES,
    NOTABLE_VARIATION,
    project_to_long_term,
)
from polaris_re.analytics.experience_hgam import (
    MIN_YEARS_FOR_EFFECT,
    YEAR_EFFECT,
    age_slope,
    year_factor,
)
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError
from polaris_re.gam.cost_model import (
    CostModel,
    Engine,
    default_engine,
    estimate_n_coef,
    fit_cost_model,
    physical_memory_gb,
    pre_run_warning,
)
from polaris_re.gam.effects import ImprovementSurface, improvement_surface, partial_effects
from polaris_re.gam.fit_report import (
    MaskedSurface,
    drop_nonpositive_exposure,
    mask_surface,
    nonpositive_exposure,
    nonpositive_exposure_message,
    saturation_lines,
    term_saturation,
)
from polaris_re.gam.hgam_adapter import HGAM_VERSION, GamFit, SmoothCall, gam, parse_formula

__all__ = ["GamRunResult", "render_gam_section", "run_gam_request"]

GAM_CACHE_KEY = "gam_hgam_fit_cache"
FAMILIES = ("poisson", "quasipoisson", "binomial", "gaussian")
FAMILY_CHOICES = (*FAMILIES, 'binomial(link="cloglog")')
"""What the page offers: the families, plus the cloglog link the R2 sensitivity cell S1 used.
``gam()`` takes the family string verbatim, so the link is never dropped."""
DEFAULT_SMOOTHS = (
    's(attained_age, bs="cr", k=8) + s(calendar_year, bs="cr", k=5) '
    '+ ti(attained_age, calendar_year, bs="cr")'
)
YEAR_EFFECT_TERMS = 's(year_effect, bs="re") + s(year_effect, bs="re", by=age_slope)'
"""Each year's own effect on deaths, and its change with age, as in ``fit_improvement``. Without
them a good or bad year is read as a trend, and the projection starts from it (ADR-281)."""
FEW_YEARS = 8
"""On this many calendar years or fewer the page warns that its band can be too narrow. It is the
largest number on which the band held the truth less than 80% of the time (ADR-281, amendment 1)."""
LOG_EXPOSURE = "log_exposure"
EXPECTED_OFFSET = "log_expected"
"""``ln(central_exposure * q_base)``, added when ``q_base`` is present (ADR-263 decision 4): the
fitted effects are then A/E multipliers on the static base, as on the older model; without
``q_base`` the offset is ``log_exposure`` and the effects are on the log mortality rate."""


AMOUNT_LOG_EXPOSURE = "log_amount_exposed"
AMOUNT_EXPECTED_OFFSET = "log_expected_amount"
AMOUNT_DEFAULT_FAMILY = "quasipoisson"
"""Amount-basis deaths are not Poisson counts (overdispersed, ADR-267), so the page starts
``quasipoisson``; the user can change it."""


def _has_year_effect(data: pl.DataFrame) -> bool:
    """Whether the page added the columns of the year effects. An uploaded column is never an
    ``Enum``, so one that happens to have the name does not count."""
    return isinstance(data.schema.get("year_effect"), pl.Enum)


def _default_offset(data: pl.DataFrame, basis: str) -> str:
    """The offset with ``q_base`` in it when that was supplied."""
    expected, exposure = (
        (AMOUNT_EXPECTED_OFFSET, AMOUNT_LOG_EXPOSURE)
        if basis == "amount"
        else (EXPECTED_OFFSET, LOG_EXPOSURE)
    )
    return expected if expected in data.columns else exposure


def default_formula(data: pl.DataFrame, basis: str = "count") -> str:
    """The starting formula: ``offset(log_expected)`` when ``q_base`` was supplied, and the year
    effects when ``data``, from :func:`prepare_frame`, has their columns.

    ``basis="amount"`` (ADR-267) models ``death_amount`` with the amount-exposed offsets, which
    carry their own names so a count-basis ``log_exposure`` already in the frame is not reused.
    """
    deaths = (AMOUNT_MEASURES if basis == "amount" else COUNT_MEASURES)[1]
    terms = [DEFAULT_SMOOTHS, f"offset({_default_offset(data, basis)})"]
    if _has_year_effect(data):
        terms.insert(1, YEAR_EFFECT_TERMS)
    return f"{deaths} ~ {' + '.join(terms)}"


HELP = (
    'An mgcv formula: s(x, bs="cr"|"tp"|"ps"|"cc", k=) with a numeric or factor by=, '
    's(f, bs="re"), ti(x, z, bs="cr"), te(x, z), factors a, a:b, numeric columns, offset(col). '
    "What hgam has not ported is refused by name."
)


YEAR_EFFECT_CAPTION = (
    'The page adds two columns for good and bad years. `s(year_effect, bs="re")` gives each '
    "calendar year its own effect on deaths, so that one bad year is not read as a trend, and the "
    "`by=age_slope` term lets that effect change with age (`age_slope` is tens of years from the "
    "average age at death). The improvement and the projection leave both out. Delete the terms to "
    "fit without them (ADR-281)."
)


@dataclass(frozen=True)
class GamRunResult:
    """Outcome of one explicit run: a fit, or a refusal/failure message (never both)."""

    engine: Engine
    fit: GamFit | None
    message: str | None
    warnings_seen: tuple[str, ...]
    seconds: float
    family: str = ""


def _with_year_effect(cells: pl.DataFrame, deaths: str) -> pl.DataFrame:
    """Add ``year_effect`` and ``age_slope``, which the formula's year effects read (ADR-281).

    Unchanged below three calendar years, where no bad year can be told from a trend, when a
    column of either name was uploaded, and when ages, years or deaths are missing or not numbers.
    """
    needed = ("attained_age", "calendar_year", deaths)
    if {"year_effect", "age_slope"} & set(cells.columns) or not set(needed) <= set(cells.columns):
        return cells
    if any(not cells.schema[c].is_numeric() for c in needed):
        return cells
    age, year, died = (cells[c].cast(pl.Float64) for c in needed)
    if not all(np.isfinite(c.to_numpy()).all() for c in (age, year, died)):  # a null is a NaN here
        return cells
    if year.n_unique() < MIN_YEARS_FOR_EFFECT or not float(died.sum()) > 0.0:
        return cells
    whole = year.cast(pl.Int64)
    slope, _centre = age_slope(age, died)
    return cells.with_columns(year_factor(whole if (whole == year).all() else year), slope)


def prepare_frame(cells: pl.DataFrame, basis: str = "count") -> pl.DataFrame:
    """Add ``log_exposure`` (and ``log_expected`` when ``q_base`` is present) from
    ``central_exposure``, and the columns of the year effects, so the default formula runs.

    ``basis="amount"`` adds ``log_amount_exposed`` / ``log_expected_amount`` from
    ``amount_exposed`` instead (ADR-267)."""
    out = _with_year_effect(cells, (AMOUNT_MEASURES if basis == "amount" else COUNT_MEASURES)[1])
    if basis == "amount":
        if AMOUNT_LOG_EXPOSURE not in out.columns and "amount_exposed" in out.columns:
            out = out.with_columns(pl.col("amount_exposed").log().alias(AMOUNT_LOG_EXPOSURE))
        if (
            AMOUNT_EXPECTED_OFFSET not in out.columns
            and "q_base" in out.columns
            and "amount_exposed" in out.columns
        ):
            out = out.with_columns(
                (pl.col("amount_exposed") * pl.col("q_base")).log().alias(AMOUNT_EXPECTED_OFFSET)
            )
        return out
    if LOG_EXPOSURE not in out.columns and "central_exposure" in out.columns:
        out = out.with_columns(pl.col("central_exposure").log().alias(LOG_EXPOSURE))
    if (
        EXPECTED_OFFSET not in out.columns
        and "q_base" in out.columns
        and "central_exposure" in out.columns
    ):
        out = out.with_columns(
            (pl.col("central_exposure") * pl.col("q_base")).log().alias(EXPECTED_OFFSET)
        )
    return out


def run_gam_request(data: pl.DataFrame, formula: str, family: str, engine: Engine) -> GamRunResult:
    """Fit once. Refusals are RESULTS shown by name; ``bam`` is never replaced by ``gam``.

    A ``bam`` fit that stops without converging is a failure here, not a fit to show: its
    iteration has diverged by then and the linear predictor can be off by more than 1 on the
    log scale. (The engine this page used before raised an error on the same kind of draw.)
    """
    import time

    t0 = time.perf_counter()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            if engine == "bam":
                fit = gam(formula, data, family, method="fREML", discrete=True)
            else:
                fit = gam(formula, data, family)
        except (PolarisValidationError, PolarisComputationError) as exc:
            return GamRunResult(
                engine,
                None,
                str(exc),
                tuple(str(w.message) for w in caught),
                time.perf_counter() - t0,
            )
    message = None
    if engine == "bam" and not fit.converged:
        message = f"bam: {NOT_CONVERGED_MARKER} in {fit.n_iterations} iterations; no fit is shown."
    return GamRunResult(
        engine,
        fit if message is None else None,
        message,
        tuple(str(w.message) for w in caught),
        time.perf_counter() - t0,
        family,
    )


def fit_signature(data: pl.DataFrame, formula: str, family: str, engine: str) -> int:
    """Content+config hash keying a fit."""
    row_hashes = data.hash_rows()
    return hash((int(row_hashes.sum()), data.height, formula, family, engine))


def effect_profiles(
    fit: GamFit, data: pl.DataFrame, formula: str, points: int = 50
) -> list[tuple[str, np.ndarray, np.ndarray, np.ndarray]]:
    """Profile of the linear predictor along each single-covariate smooth.

    Other numeric columns sit at their median, factors at their first level, the offset at 0
    (so the level is a profile, not a population average). Returns
    ``(covariate, grid, link, link_se)``. MEASUREMENT of the fitted model against itself.
    """
    parsed = parse_formula(formula)
    out: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]] = []
    seen: set[str] = set()
    for term in parsed.terms:
        if not isinstance(term, SmoothCall) or term.basis == "re":
            continue
        if term.variable in seen:
            continue
        seen.add(term.variable)
        col = data.get_column(term.variable).cast(pl.Float64)
        grid = np.linspace(float(col.min()), float(col.max()), points)  # type: ignore[arg-type]
        base: dict[str, object] = {}
        for name in fit.numeric_columns:
            base[name] = float(data.get_column(name).cast(pl.Float64).median())  # type: ignore[arg-type]
        for name, levels in fit.factor_levels.items():
            base[name] = levels[0]
        if parsed.offset is not None:
            base[parsed.offset] = 0.0
        frame = pl.DataFrame({k: [v] * points for k, v in base.items()}).with_columns(
            pl.Series(term.variable, grid)
        )
        for name in fit.factor_levels:
            frame = frame.with_columns(pl.col(name).cast(pl.String))
        link, se = fit.predict(frame, "link", se_fit=True)
        out.append((term.variable, grid, np.asarray(link), np.asarray(se)))
    return out


def _model() -> CostModel:
    return fit_cost_model()


def render_gam_section(cells: pl.DataFrame, basis: str = "count") -> None:
    """Render the section. ``cells`` is the frame the page already loaded; ``basis`` is the
    page's experience basis (``count`` or ``amount``, ADR-267)."""
    st.divider()
    st.header("GAM (HGAM fitter) — read-only")
    st.caption(
        f"Fits the `hgam` package ({HGAM_VERSION}) on the loaded data. `hgam` is tested against "
        "R's mgcv in its own repository; that comparison is not re-run here. Numbers are "
        "labelled with their engine. Nothing on this section feeds pricing."
    )
    n_bad = nonpositive_exposure(cells, basis)
    if n_bad:
        st.error(nonpositive_exposure_message(n_bad, cells.height))
        if not st.checkbox(f"Drop these rows ({n_bad})", value=False, key="gam_drop_bad_exposure"):
            return
        cells = drop_nonpositive_exposure(cells, basis)
        st.caption(f"Dropped {n_bad} row(s) with non-positive exposure; {cells.height} remain.")
        if cells.height == 0:
            st.error("No rows remain after dropping non-positive exposure.")
            return
    data = prepare_frame(cells, basis)
    n_rows = data.height
    if basis == "amount":
        missing_amount = [
            name
            for name, present in (
                ("amount_exposed", AMOUNT_LOG_EXPOSURE in data.columns),
                ("death_amount", "death_amount" in data.columns),
            )
            if not present
        ]
        if missing_amount:
            st.error(
                f"The amount basis needs the column(s) {missing_amount}: `amount_exposed` "
                "builds the offset and `death_amount` is the response."
            )
            return
        st.caption(
            "Amount basis: the response is `death_amount`, the offset is ln(`amount_exposed`) "
            "(`log_amount_exposed`), and the family starts as quasipoisson because amount "
            "deaths are overdispersed relative to Poisson counts (ADR-267)."
        )
    elif "log_exposure" in data.columns and "log_exposure" not in cells.columns:
        st.caption("`log_exposure` = ln(`central_exposure`) was added for the offset.")
    start = default_formula(data, basis)
    # A key for each starting formula, so that an edit made for other data is not kept for data that
    # lacks its columns.
    with_q_base = _default_offset(data, basis) in (EXPECTED_OFFSET, AMOUNT_EXPECTED_OFFSET)
    formula = st.text_input(
        "Formula",
        value=start,
        help=HELP,
        key=(
            f"gam_formula_{'amount_' if basis == 'amount' else ''}"
            f"{'qbase' if with_q_base else 'plain'}"
            f"{'' if _has_year_effect(data) else '_no_year_effect'}"
        ),
    )
    if _has_year_effect(data):
        st.caption(YEAR_EFFECT_CAPTION)
    c1, c2 = st.columns(2)
    family = c1.selectbox(
        "Family",
        list(FAMILY_CHOICES),
        index=FAMILY_CHOICES.index(AMOUNT_DEFAULT_FAMILY) if basis == "amount" else 0,
        key="gam_family_amount" if basis == "amount" else "gam_family",
    )
    dflt = default_engine(n_rows)
    engine = cast(
        Engine,
        c2.selectbox(
            "Engine",
            ["gam", "bam"],
            index=0 if dflt == "gam" else 1,
            key=f"gam_engine_{dflt}",
            help="Default: gam at or below 300,000 rows, bam above. Select either at any size.",
        ),
    )
    try:
        n_coef = estimate_n_coef(formula, data)
        warn = pre_run_warning(
            _model(),
            engine,
            n_rows,
            n_coef,
            available_gb=physical_memory_gb(),
        )
    except PolarisValidationError as exc:
        st.error(f"Formula refused: {exc}")
        return
    body = "\n\n".join(f"- {line}" for line in warn.lines)
    {"info": st.info, "warning": st.warning, "error": st.error}[warn.level](body)
    override = (
        st.checkbox("Attempt anyway", value=False, key="gam_override") if warn.blocked else False
    )
    if st.button("Run GAM fit", disabled=warn.blocked and not override, key="gam_run"):
        with st.spinner(f"Fitting with {engine}…"):
            res = run_gam_request(data, formula, family, engine)
        cast(MutableMapping[str, object], st.session_state)[GAM_CACHE_KEY] = (
            fit_signature(data, formula, family, engine),
            res,
        )
    cached = st.session_state.get(GAM_CACHE_KEY)
    if not (
        isinstance(cached, tuple) and cached[0] == fit_signature(data, formula, family, engine)
    ):
        if cached is not None:
            st.caption("Inputs changed since the last run; press Run again.")
        return
    _show(cached[1], data, formula, basis)


NOT_PD_MARKER = "not positive definite"
NOT_CONVERGED_MARKER = "the performance iteration did not converge"


def failure_hint(message: str) -> str | None:
    """Plain-language reading of a known refusal (S3, ADR-267), or ``None``.

    The ``bam`` "X'WX + S_lambda is not positive definite" refusal is data dependent (the same
    formula fits other draws; ADR-266 side finding): the design is not identified at the
    working weights. A ``bam`` iteration that does not converge is data dependent in the same
    way. The hint states that and the two options the page offers; it does not claim a cause
    beyond that. The ``bam`` engine is never replaced by ``gam`` silently.
    """
    if NOT_CONVERGED_MARKER in message:
        return (
            "The `bam` engine did not settle on smoothing parameters for this data and formula. "
            "This is data dependent, not a page error. Options: lower `k` on the smooths, drop a "
            "term, or select the `gam` engine and run again (a different, slower solver; the "
            "page never switches engines for you)."
        )
    if NOT_PD_MARKER in message:
        return (
            "The `bam` engine could not factor X'WX + S for this data and formula: the design "
            "is not identified (for example a smooth with more basis functions than the data "
            "can support, or empty cells). This is data dependent, not a page error. Options: "
            "lower `k` on the smooths, drop a term, or select the `gam` engine and run again "
            "(a different, slower solver; the page never switches engines for you)."
        )
    return None


DEVIANCE_EXPLAINED_NOTE = (
    "Deviance explained: with an offset, `bam`'s figure ignores the offset and `gam`'s "
    "includes it, as in mgcv. Do not compare the two."
)
"""Shown under every fit summary (ADR-268): the two engines take the null deviance differently."""

# Substrings identifying NumPy/SciPy numerical warnings raised during REML optimisation (R-04).
NUMERICAL_WARNING_PATTERNS = ("slogdet", "divide by zero", "overflow", "invalid value")


def _show(res: GamRunResult, data: pl.DataFrame, formula: str, basis: str = "count") -> None:
    st.subheader(f"Result — engine: {res.engine}")
    if res.fit is None:
        st.error(f"Refused / failed: {res.message}")
        hint = failure_hint(res.message or "")
        if hint:
            st.info(hint)
        return
    fit = res.fit
    st.caption(f"Fit took {res.seconds:.1f} s (MEASUREMENT on this machine).")
    # Numerical warnings (slogdet, divide-by-zero, overflow, invalid value) arise during
    # optimisation and have not been characterised as specific to any failure mode.  We keep
    # them but don't expose raw NumPy internals on a user-facing surface:
    # - when the fit converged: a brief caption noting numerical events occurred is enough.
    # - when the fit did NOT converge: show the raw text in a collapsed expander so the
    #   evidence is preserved for diagnosis without cluttering the normal path.
    numerical_events = [
        w for w in res.warnings_seen if any(p in w.lower() for p in NUMERICAL_WARNING_PATTERNS)
    ]
    user_warnings = [
        w for w in res.warnings_seen if not any(p in w.lower() for p in NUMERICAL_WARNING_PATTERNS)
    ]
    if numerical_events:
        if fit.converged:
            st.caption("Numerical events occurred during optimisation — fit converged.")
        else:
            with st.expander("Numerical warnings (fit did NOT converge)", expanded=True):
                for w in numerical_events:
                    st.warning(w)
    for w in user_warnings:
        st.warning(w)
    m1, m2, m3 = st.columns(3)
    m1.metric("edf total", f"{fit.edf_total:.2f}")
    m2.metric("Converged", "yes" if fit.converged else "NO")
    m3.metric("Iterations", f"{fit.n_function_evals}")
    st.dataframe(
        pl.DataFrame(
            {"term": list(fit.edf_per_term), "edf": [float(v) for v in fit.edf_per_term.values()]}
        ).to_pandas(),
        use_container_width=True,
    )
    sat = term_saturation(fit)
    if sat:
        st.dataframe(
            pl.DataFrame(
                {
                    "smooth": [t.label for t in sat],
                    "edf": [t.edf for t in sat],
                    "coefficients": [t.n_coef for t in sat],
                    "edf / coefficients": [t.ratio for t in sat],
                    "saturated": [t.saturated for t in sat],
                }
            ).to_pandas(),
            use_container_width=True,
        )
    variation = float(fit.dispersion.pearson)
    if res.family == "poisson" and variation > NOTABLE_VARIATION:
        st.warning(
            f"These deaths vary {variation:.1f} times as much as the poisson family allows. The "
            "fit takes that for signal: it smooths too little and its bands are too narrow. "
            "Choose quasipoisson and run again (ADR-275, amendment 1)."
        )
    for line in saturation_lines(fit):
        st.warning(f"Basis saturation — {line}")
    try:
        st.code(str(fit.summary()))
        st.caption(DEVIANCE_EXPLAINED_NOTE)
    except PolarisValidationError as exc:
        st.info(f"Fit summary not available: {exc} Review EDF per term in the table above.")
    _show_effects(fit, data, res.engine)
    _show_surface(fit, data, res.engine, basis)


def _show_effects(fit: GamFit, data: pl.DataFrame, engine: Engine) -> None:
    st.subheader(f"Partial effects — engine: {engine}")
    st.caption(
        "MEASUREMENT of the fitted model (own criterion). Each term alone: intercept, offset "
        "and the other terms excluded (plot.gam convention); smooths are centred over the "
        "training rows; band = 2 x se from the term's block of the conditional Vp."
    )
    try:
        effects = partial_effects(fit, data)
    except PolarisValidationError as exc:
        st.info(f"No partial effects: {exc}")
        return
    for e in effects:
        if e.kind == "curve":
            fig, ax = plt.subplots(figsize=(5, 3))
            ax.plot(e.axes[0], e.effect)
            ax.fill_between(e.axes[0], e.effect - 2 * e.se, e.effect + 2 * e.se, alpha=0.25)
            ax.set_xlabel(e.variables[0])
            ax.set_title(f"{engine}: {e.label}")
        elif e.kind == "surface":
            fig, ax = plt.subplots(figsize=(5, 3.5))
            mesh = ax.pcolormesh(e.axes[1], e.axes[0], e.effect, shading="auto")
            fig.colorbar(mesh, ax=ax)
            ax.set_xlabel(e.variables[1])
            ax.set_ylabel(e.variables[0])
            ax.set_title(f"{engine}: {e.label}")
        else:
            fig, ax = plt.subplots(figsize=(min(max(5.0, 0.3 * len(e.effect)), 15.0), 3))
            ax.errorbar(range(len(e.effect)), e.effect, yerr=2 * e.se, fmt="o")
            ax.set_xticks(range(len(e.effect)), e.level_names, rotation=45)
            ax.set_title(f"{engine}: {e.label}")
        st.pyplot(fig)
        plt.close(fig)
        if e.note:
            st.caption(e.note)


def surface_csv(s: ImprovementSurface, mask: MaskedSurface | None = None) -> str:
    """The download: one row per (age, year) cell with the delta-method band.

    With a ``mask``, masked cells carry no values (null) and a ``mask_reason`` (ADR-265).
    """
    if mask is not None:
        grid = pl.DataFrame(
            {
                s.age_var: np.repeat(s.ages, s.years.size),
                s.year_var: np.tile(s.years, s.ages.size),
                "mi": mask.apply(s.mi).reshape(-1),
                "mi_lower": mask.apply(s.mi_lower).reshape(-1),
                "mi_upper": mask.apply(s.mi_upper).reshape(-1),
                "mi_se": mask.apply(s.mi_se).reshape(-1),
                "mask_reason": mask.reason().reshape(-1).astype(str),
            },
            nan_to_null=True,
        )
        buf = io.StringIO()
        grid.write_csv(buf)
        return buf.getvalue()
    grid = pl.DataFrame(
        {
            s.age_var: np.repeat(s.ages, s.years.size),
            s.year_var: np.tile(s.years, s.ages.size),
            "mi": s.mi.reshape(-1),
            "mi_lower": s.mi_lower.reshape(-1),
            "mi_upper": s.mi_upper.reshape(-1),
            "mi_se": s.mi_se.reshape(-1),
        }
    )
    buf = io.StringIO()
    grid.write_csv(buf)
    return buf.getvalue()


def year_effect_note(fit: GamFit) -> str:
    """What the surface, and the projection from it, make of good and bad years."""
    if YEAR_EFFECT in fit.smooth_labels:
        return (
            "Good and bad years are left out: this is the underlying improvement, and a single "
            "year's deaths can stray from it by that year's effect, shown above."
        )
    return (
        "The formula has no year effect, so a good or bad year counts as improvement here, and the "
        "projection starts from it (ADR-281)."
    )


def few_years_warning(fit: GamFit, data: pl.DataFrame, year_var: str, level: float) -> str | None:
    """That the band can be too narrow on few calendar years; ``None`` when there are enough.

    The figures are for the page's formula on made-up data, with its year effects and without them.
    """
    n_years = data[year_var].cast(pl.Float64).floor().drop_nulls().n_unique()
    if n_years > FEW_YEARS:
        return None
    held = (
        "6 to 8 times in 10"
        if YEAR_EFFECT in fit.smooth_labels
        else "about 4 times in 10 for a formula without year effects, like this one"
    )
    return (
        f"Only {n_years} calendar years of data, so the {level:.0%} band can be too narrow: in so "
        "few years a good or bad year is hard to tell from a trend. In tests on made-up data of 3 "
        f"to {FEW_YEARS} years, with 500,000 deaths a year and years about 1% above or below the "
        "trend, the band of the last year, where the projection starts, held the true improvement "
        f"{held}. With 10,000 deaths a year it was about 9 times in 10 (ADR-281, amendment 1)."
    )


def _show_surface(fit: GamFit, data: pl.DataFrame, engine: Engine, basis: str = "count") -> None:
    st.subheader(f"Improvement surface MI_x(y) — engine: {engine}")
    st.warning(
        "MEASUREMENT: not an actuarial recommendation, not fed to pricing. "
        f"MI_x(y) = 1 - exp(eta(x,y) - eta(x,y-1)) from the {engine} fit; band = delta method "
        "on the contrast, Var = D Vp D^T. With a q_base offset this is the year-on-year change "
        "in the A/E multiplier on q_base, i.e. total improvement only if q_base does not "
        "itself vary by calendar year."
    )
    try:
        s = improvement_surface(fit, data)
    except PolarisValidationError as exc:
        st.info(f"No improvement surface: {exc}")
        return
    mask = mask_surface(s, data, basis=basis)
    st.info(
        f"{mask.summary()} Masked cells are not plotted as values and are blank in the "
        "download (MEASUREMENT, ADR-265)."
    )
    fig, ax = plt.subplots(figsize=(6, 3.5))
    mesh = ax.pcolormesh(s.years, s.ages, np.ma.masked_invalid(mask.apply(s.mi)), shading="auto")
    fig.colorbar(mesh, ax=ax, label="MI")
    ax.set_xlabel(s.year_var)
    ax.set_ylabel(s.age_var)
    ax.set_title(f"{engine}: MI_x(y)")
    st.pyplot(fig)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(6, 3.5))
    width = s.mi_upper - s.mi_lower
    mesh = ax.pcolormesh(s.years, s.ages, width, shading="auto")
    fig.colorbar(mesh, ax=ax, label=f"{s.level:.0%} band width")
    ax.set_xlabel(s.year_var)
    ax.set_ylabel(s.age_var)
    ax.set_title(f"{engine}: where the surface is poorly identified")
    st.pyplot(fig)
    plt.close(fig)
    ours = ("year_effect", "age_slope") if _has_year_effect(data) else ()
    held = {k: v for k, v in s.reference.items() if k not in ours}
    st.caption(
        "Other covariates held at: "
        + (", ".join(f"{k} {v}" for k, v in held.items()) or "none")
        + "."
    )
    st.caption(year_effect_note(fit))
    few_years = few_years_warning(fit, data, s.year_var, s.level)
    if few_years:
        st.warning(few_years)
    st.download_button(
        "Download MI surface (CSV, HGAM)",
        data=surface_csv(s, mask),
        file_name="hgam_mi_surface.csv",
        mime="text/csv",
        key="hgam_mi_download",
    )
    _show_projection(s, mask, engine)


def _show_projection(s: ImprovementSurface, mask: MaskedSurface, engine: Engine) -> None:
    """A fan from the last fitted year to a long-term rate, for one age at a time (ADR-276)."""
    from polaris_re.viz.experience_plots import plot_mi_projection

    st.subheader(f"Forward projection — engine: {engine}")
    shown = ~mask.masked[:, -1]
    if not shown.any():
        st.info("No projection: every age is masked in the last year, where it would start.")
        return
    c1, c2, c3 = st.columns(3)
    ages = s.ages[shown].astype(np.int64)
    age = c1.selectbox("Age", ages.tolist(), index=ages.size // 2, key="gam_projection_age")
    horizon = c2.number_input(
        "Years ahead", min_value=1, max_value=60, value=25, key="gam_projection_horizon"
    )
    rate = c3.number_input(
        "Long-term improvement rate",
        min_value=-0.05,
        max_value=0.05,
        value=0.01,
        step=0.001,
        format="%.3f",
        key="gam_projection_rate",
    )
    projection = project_to_long_term(
        ages,
        int(s.years[-1]),
        s.mi[shown, -1],
        s.mi_se[shown, -1],
        horizon_years=int(horizon),
        long_term_rate=float(rate),
        confidence_level=s.level,
    )
    fig = plot_mi_projection(projection, age=int(age), band_kind="confidence")
    st.pyplot(fig)
    plt.close(fig)
    st.caption(
        f"MEASUREMENT: starts at the fitted improvement of {int(s.years[-1])} and moves to the "
        f"long-term rate over {projection.convergence_period} years. The long-term rate is your "
        "assumption, so the band shows only the uncertainty of the starting rate and closes there. "
        "Ages masked in the last year are left out."
    )
