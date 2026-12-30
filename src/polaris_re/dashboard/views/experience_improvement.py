"""Page 10: Mortality Improvement — fit an experience GAM and read its improvement surface.

The user loads the built-in sample or uploads grouped-cell experience, and the page hands it to
:mod:`polaris_re.dashboard.views.gam_fit_section`, which fits the published ``hgam`` package and
shows the effects, the improvement surface ``MI_x(y)`` and a forward projection. Nothing here
feeds pricing. The older models' views went with ADR-276.

CSV columns:
    - ``attained_age``    (int):   attained age of the cell
    - ``calendar_year``   (int):   experience calendar year (>1 distinct value)
    - ``q_base``          (float): static select-and-ultimate base rate in (0, 1]; optional, and
      without it the fit is of the mortality rate and not of A/E
    - ``central_exposure`` and ``death_count`` for the count basis, ``amount_exposed`` and
      ``death_amount`` for the amount basis
    - any other column the formula names (``sex``, ``smoker``, ...)

The versioned improvement-scale selector is on the Deal Pricing page (ADR-148).
"""

import importlib.util
import io
from typing import Protocol

import numpy as np
import polars as pl
import streamlit as st  # type: ignore[import-untyped]

__all__ = ["page_experience_improvement"]


# --- Sample data (pinned; no wall-clock dependence, ADR-074) --------------------

# A compact grid keeps the interactive/AppTest fit sub-second while still
# spanning enough ages and years for the tensor surface to be identified.
_SAMPLE_AGES: tuple[int, int] = (40, 65)
_SAMPLE_YEARS: tuple[int, int] = (2012, 2020)
_SAMPLE_MI: float = 0.015
"""Flat 1.5%/yr improvement baked into the sample so a fit recovers a clean,
interpretable surface."""


def _sample_q_base(age: int) -> float:
    """A smooth, increasing static base rate ``q_base(age)`` in (0, 1)."""
    return 0.004 * float(np.exp(0.08 * (age - 45.0)))


def _sample_cells() -> pl.DataFrame:
    """Built-in grouped-cell experience: ``q_base(age)·(1-mi)^(year-base)``.

    Deaths are the expected count under a flat 1.5%/yr improvement, so the
    diagnostics render a clean, recoverable surface on the demo path. All ages
    and years are pinned literals (ADR-074 — no ``date.today()``).
    """
    base_year = _SAMPLE_YEARS[0]
    ages = range(_SAMPLE_AGES[0], _SAMPLE_AGES[1] + 1)
    years = range(_SAMPLE_YEARS[0], _SAMPLE_YEARS[1] + 1)
    rows: list[tuple[int, int, float, float, float]] = []
    for a in ages:
        q0 = _sample_q_base(a)
        for y in years:
            actual_q = q0 * (1.0 - _SAMPLE_MI) ** (y - base_year)
            rows.append((a, y, q0, 2.0e6, 2.0e6 * actual_q))
    return pl.DataFrame(
        rows,
        schema=["attained_age", "calendar_year", "q_base", "central_exposure", "death_count"],
        orient="row",
    )


class _BytesUpload(Protocol):
    """Structural type for any object exposing Streamlit's ``UploadedFile.getvalue()``."""

    def getvalue(self) -> bytes: ...


def _read_uploaded_csv(uploaded: _BytesUpload) -> pl.DataFrame:
    """Parse an uploaded CSV's bytes into a Polars DataFrame."""
    return pl.read_csv(io.BytesIO(uploaded.getvalue()))


def _render_hgam_section(cells: pl.DataFrame, basis: str) -> None:
    """The HGAM section, or how to install it: ``hgam`` is an optional extra (it is GPL)."""
    if importlib.util.find_spec("hgam") is None:
        st.divider()
        st.header("GAM (HGAM fitter) — read-only")
        st.info(
            "This section needs the optional `hgam` package, which is not installed. Install it "
            "with `uv sync --all-extras` (or add `--extra hgam` to yours) and restart the "
            "dashboard."
        )
        return
    from polaris_re.dashboard.views.gam_fit_section import render_gam_section

    render_gam_section(cells, basis)


def page_experience_improvement() -> None:
    """Mortality Improvement page."""
    st.header("Mortality Improvement (Experience-GAM Diagnostics)")
    st.caption(
        "Inspect a fitted data-driven mortality-improvement surface (A4' epic). "
        "Load the built-in sample or upload a grouped-cell experience CSV with "
        "`attained_age`, `calendar_year`, `q_base`, and the exposure/deaths pair, "
        "then run a fit to see its effects, the `MI_x(y)` surface and a forward "
        "projection. This page is diagnostics only — it does not "
        "change any pricing output."
    )

    # --- Data source ---
    source = st.radio("Data source", ["Sample data", "Upload CSV"], horizontal=True)

    basis = st.selectbox(
        "Experience basis",
        ["count", "amount"],
        help="'count' uses central_exposure/death_count; 'amount' uses "
        "amount_exposed/death_amount (overdispersed → wider bands).",
    )

    cells: pl.DataFrame | None = None
    if source == "Sample data":
        cells = _sample_cells()
        st.info(
            f"Using built-in sample: ages {_SAMPLE_AGES[0]}-{_SAMPLE_AGES[1]} x "
            f"years {_SAMPLE_YEARS[0]}-{_SAMPLE_YEARS[1]}, flat "
            f"{_SAMPLE_MI:.1%}/yr improvement (count basis)."
        )
        if basis == "amount":
            st.warning(
                "The built-in sample carries the count basis only. Switch to "
                "'count', or upload an amount-basis CSV."
            )
            return
    else:
        uploaded = st.file_uploader("Experience CSV", type=["csv"])
        if uploaded is not None:
            try:
                cells = _read_uploaded_csv(uploaded)
                st.success(f"Loaded {len(cells):,} rows from {uploaded.name}")
            except Exception as exc:  # broad — surface any parse error to the UI
                st.error(f"Failed to read CSV: {exc}")
                return

    if cells is None:
        st.caption("Upload a CSV above to begin, or switch to **Sample data**.")
        return

    with st.expander("Preview data", expanded=False):
        st.dataframe(cells.head(20).to_pandas(), use_container_width=True)

    _render_hgam_section(cells, basis)

    st.caption(
        "Diagnostics only. To price on an improvement basis, save one with "
        "`polaris experience save` and choose its version on the Deal Pricing page (ADR-148)."
    )
