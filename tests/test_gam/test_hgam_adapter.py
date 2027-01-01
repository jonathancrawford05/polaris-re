"""The adapter over the published ``hgam`` package: Polars in, Polaris exceptions out.

Own-criterion checks of the adapter, not parity evidence: ``hgam`` is compared with ``mgcv`` in
its own repository.
"""

import ast
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from hgam.errors import HgamNotImplementedError
from hgam.frontend.api import gam as hgam_gam

import polaris_re
import polaris_re.gam
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError
from polaris_re.gam import hgam_adapter
from polaris_re.gam.cost_model import estimate_n_coef
from polaris_re.gam.effects import improvement_surface, partial_effects
from polaris_re.gam.hgam_adapter import gam, parse_formula

BAM = {"method": "fREML", "discrete": True}
PAGE_FORMULA = (
    'd ~ s(attained_age, bs="cr", k=8) + s(calendar_year, bs="cr", k=5) '
    '+ ti(attained_age, calendar_year, bs="cr") + offset(e)'
)


def _frame(seed: int = 7, n: int = 500) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    x = rng.uniform(0.0, 6.0, n)
    z = rng.uniform(0.0, 1.0, n)
    f = rng.choice(["a", "b", "c"], n)
    eta = np.where(f == "a", np.sin(x), np.cos(x)) + z
    return pl.DataFrame({"x": x, "z": z, "f": f, "y": eta + rng.normal(0.0, 0.5, n)})


def _cells(seed: int = 1, constant_exposure: bool = False) -> pl.DataFrame:
    """Synthetic age x year counts whose improvement varies by age AND year (so ``ti`` is real)."""
    rng = np.random.default_rng(seed)
    a = np.repeat(np.arange(40, 71), 16).astype(float)
    y = np.tile(np.arange(2005, 2021), 31).astype(float)
    expo = np.full(a.size, 5.0e4) if constant_exposure else rng.uniform(2.0e4, 8.0e4, a.size)
    t = (y - 2005.0) / 15.0
    log_q = np.log(0.004) + 0.08 * (a - 45.0) + 0.15 * np.sin(a / 5.0) - 0.4 * t**2
    log_q = log_q + 0.3 * t * np.cos(a / 6.0)
    return pl.DataFrame(
        {
            "attained_age": a,
            "calendar_year": y,
            "d": rng.poisson(expo * np.exp(log_q)).astype(float),
            "e": np.log(expo),
        }
    )


# --- data in ------------------------------------------------------------------------------


def test_a_polars_frame_gives_exactly_the_fit_hgam_gives_on_arrays() -> None:
    d = _frame()
    formula = 'y ~ f + s(x, bs="cr", by=f, k=6) + s(z, bs="cr", k=5)'
    fit = gam(formula, d, "gaussian")
    raw = hgam_gam(formula, {c: d.get_column(c).to_numpy() for c in d.columns}, "gaussian")
    np.testing.assert_array_equal(fit.coef, raw.coef)
    link, se = fit.predict(d.head(20), se_fit=True)
    raw_link, raw_se = raw.predict(
        {c: d.head(20).get_column(c).to_numpy() for c in d.columns}, se_fit=True
    )
    np.testing.assert_array_equal(link, raw_link)
    np.testing.assert_array_equal(se, raw_se)


def test_text_levels_sort_as_r_does_and_an_enum_keeps_its_declared_order() -> None:
    d = _frame()
    formula = 'y ~ f + s(x, bs="cr", k=6)'
    assert gam(formula, d, "gaussian").factor_levels["f"] == ("a", "b", "c")
    as_cat = d.with_columns(pl.col("f").cast(pl.Categorical))
    assert gam(formula, as_cat, "gaussian").factor_levels["f"] == ("a", "b", "c")
    as_enum = d.with_columns(pl.col("f").cast(pl.Enum(["c", "a", "b"])))
    fit = gam(formula, as_enum, "gaussian")
    assert fit.factor_levels["f"] == ("c", "a", "b")
    np.testing.assert_allclose(fit.predict(d), gam(formula, d, "gaussian").predict(d), atol=1e-6)


def test_integer_and_decimal_columns_are_numbers() -> None:
    d = _frame().with_columns((pl.col("x") * 10).round().alias("x"))
    want = gam('y ~ s(x, bs="cr", k=6)', d, "gaussian").eta
    as_int = d.with_columns(pl.col("x").cast(pl.Int32))
    as_dec = d.with_columns(pl.Series("x", [Decimal(int(v)) for v in d["x"]]))
    for other in (as_int, as_dec):
        np.testing.assert_array_equal(gam('y ~ s(x, bs="cr", k=6)', other, "gaussian").eta, want)


def test_a_bad_column_is_refused_by_name_only_when_the_formula_uses_it() -> None:
    d = _frame().with_columns(
        pl.when(pl.col("z") > 0.1).then(pl.col("z")).alias("holes"),
        pl.lit(date(2020, 1, 1)).alias("day"),
        (pl.col("z") > 0.5).alias("flag"),
    )
    assert gam('y ~ s(x, bs="cr", k=5)', d, "gaussian").converged
    for name in ("holes", "day", "flag", "absent"):
        with pytest.raises(PolarisValidationError, match=name):
            gam(f'y ~ s({name}, bs="cr", k=5)', d, "gaussian")
    with pytest.raises(PolarisValidationError, match="polars DataFrame"):
        gam("y ~ s(x)", d.to_dict(as_series=False), "gaussian")  # type: ignore[arg-type]


# --- errors out ---------------------------------------------------------------------------


def test_hgam_errors_arrive_as_polaris_errors_with_the_message_and_cause() -> None:
    d = _frame()
    with pytest.raises(PolarisValidationError, match=r"log\(\)") as info:
        gam("y ~ log(x)", d, "gaussian")
    assert isinstance(info.value.__cause__, HgamNotImplementedError)
    with pytest.raises(PolarisValidationError, match="unbalanced"):
        parse_formula("y ~ s(x")
    fit = gam('y ~ f + s(x, bs="cr", k=5)', d, "gaussian")
    with pytest.raises(PolarisValidationError, match="'q'"):
        fit.predict(d.with_columns(pl.lit("q").alias("f")))
    with pytest.raises(PolarisValidationError, match="no column 'x'"):
        fit.predict(d.drop("x"))


@pytest.mark.parametrize("error", [ValueError, np.linalg.LinAlgError])
def test_a_numpy_failure_inside_the_fit_is_a_computation_error(
    error: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise error("array must not contain infs or NaNs")

    monkeypatch.setattr(hgam_adapter._api, "gam", fail)
    with pytest.raises(PolarisComputationError, match=r"failed numerically \(array must") as info:
        gam('y ~ s(x, bs="cr", k=5)', _frame(), "gaussian")
    assert isinstance(info.value.__cause__, error)


@pytest.mark.parametrize("scale", [1.0, 1.0e9])
@pytest.mark.parametrize(
    "formula",
    [PAGE_FORMULA.replace(" + offset(e)", ""), 'd ~ te(attained_age, calendar_year, bs="cr")'],
)
def test_gam_fits_large_counts_with_no_offset(formula: str, scale: float) -> None:
    """Closed form: under a log link the intercept absorbs a constant offset, so ``eta`` is that of
    the fit with the log of the average count as its offset. ``hgam`` before 0.6.1 stopped with an
    error once the largest count passed about 70, as when the offset is deleted on the page."""
    d = _cells().with_columns(pl.col("d") * scale)
    d = d.with_columns(pl.lit(np.log(d["d"].to_numpy().mean())).alias("level"))
    assert d["d"].max() > 1000.0  # type: ignore[operator]
    bare = gam(formula, d, "poisson")
    fit = gam(f"{formula} + offset(level)", d, "poisson")
    assert bare.converged and fit.converged
    np.testing.assert_allclose(bare.eta, fit.eta, atol=1e-3)


# --- a constant offset or weights column in bam -------------------------------------------


def test_bam_with_a_constant_offset_has_the_linear_predictor_of_the_fit_without_it() -> None:
    """Closed form: under a log link the intercept absorbs a constant offset, so ``eta`` is that of
    the fit without it. Equal exposure in every cell is ordinary, and ``hgam`` before 0.4 refused
    the column. (The intercept alone is not compared: it moves with the rows ``bam`` centres each
    smooth over.)"""
    d = _cells(constant_exposure=True)
    fit = gam(PAGE_FORMULA, d, "poisson", **BAM)
    bare = gam(PAGE_FORMULA.replace(" + offset(e)", ""), d, "poisson", **BAM)
    assert fit.converged and bare.converged
    np.testing.assert_allclose(fit.eta, bare.eta, atol=1e-3)
    np.testing.assert_allclose(fit.predict(d), fit.eta, atol=1e-9)
    assert d["e"].n_unique() == 1  # the caller's frame is not written to


def test_bam_with_constant_weights_and_an_offset_argument() -> None:
    d = _cells(constant_exposure=True).with_columns(pl.lit(1.0).alias("w"))
    formula = PAGE_FORMULA.replace(" + offset(e)", "")
    fit = gam(formula, d, "poisson", weights="w", offset="e", **BAM)
    bare = gam(formula, d, "poisson", **BAM)
    np.testing.assert_allclose(fit.eta, bare.eta, atol=1e-3)


def test_a_constant_smooth_covariate_is_still_refused() -> None:
    d = _frame().with_columns(pl.lit(2.0).alias("x"))
    for engine in ({}, BAM):
        with pytest.raises(PolarisValidationError):
            gam('y ~ s(x, bs="cr", k=5) + s(z, bs="cr", k=5)', d, "gaussian", **engine)


# --- every term kind the page can draw ----------------------------------------------------


@pytest.mark.parametrize(
    "terms",
    [
        'f + s(x, bs="cr", by=f, k=6)',
        's(x, bs="cc", k=6)',
        's(x, bs="ps", by=z, k=6)',
        's(f, bs="re") + s(x)',
        "te(x, z)",
        'ti(x, z, bs="cr")',
        's(f, x, bs="sz", k=5, xt=list(bs="cr"))',
        's(x, f, bs="fs", k=5, xt="cr")',
        "z + s(x)",
        "s(x) + s(x, by=f)",
    ],
)
def test_coefficient_estimate_and_effects_cover_every_term_kind(terms: str) -> None:
    d = _frame()
    fit = gam(f"y ~ {terms}", d, "gaussian", **BAM)
    assert estimate_n_coef(f"y ~ {terms}", d) == len(fit.coef_full)
    effects = partial_effects(fit, d, points=8)
    assert {e.label.split("[")[0] for e in effects} == {s.term.label for s in fit.term_states}


@pytest.mark.parametrize(
    "terms",
    ['f + s(x, bs="cr", by=f, k=9)', 'f + s(x, f, bs="fs", k=9, xt="cr")'],
    ids=["by", "fs"],
)
def test_each_level_of_a_factor_smooth_gets_its_own_curve(terms: str) -> None:
    """Closed form: level ``a`` follows ``sin(x)``, levels ``b`` and ``c`` follow ``cos(x)``. Before
    this module moved to ``hgam`` every factor-``by`` curve after the first level was drawn as 0."""
    d = _frame(n=3000)
    fit = gam(f"y ~ {terms}", d, "gaussian", **BAM)
    curves = [e for e in partial_effects(fit, d) if e.kind == "curve"]
    assert len(curves) == 3
    for e, truth in zip(curves, (np.sin, np.cos, np.cos), strict=True):
        t = truth(e.axes[0])
        np.testing.assert_allclose(e.effect - e.effect.mean(), t - t.mean(), atol=0.25)


def test_a_linear_year_term_has_an_improvement_surface() -> None:
    """Closed form: with a linear year term ``MI = 1 - exp(beta)`` in every cell."""
    d = _cells()
    fit = gam('d ~ calendar_year + s(attained_age, bs="cr", k=8) + offset(e)', d, "poisson")
    s = improvement_surface(fit, d)
    np.testing.assert_allclose(s.mi, 1.0 - np.exp(fit.coef_full[1]), rtol=1e-9)


# --- the package's public names -----------------------------------------------------------


def test_unconditional_errors_work_for_bam_and_are_refused_for_a_gam_with_fs() -> None:
    """``hgam`` 0.5.0. Own-criterion: the correction for estimated smoothing parameters can only
    widen a standard error."""
    data = _cells()
    big = gam(PAGE_FORMULA, data, "poisson", **BAM)
    _, se = big.predict(data, "link", se_fit=True)
    _, se_c = big.predict(data, "link", se_fit=True, unconditional=True)
    assert np.all(se_c >= se * (1 - 1e-12)) and np.any(se_c > se)
    surface = improvement_surface(big, data)
    wider = improvement_surface(big, data, unconditional=True)
    np.testing.assert_array_equal(surface.mi, wider.mi)

    fs = gam('y ~ s(x, f, bs="fs", k=5, xt=list(bs="cr"))', _frame(), "gaussian")
    assert fs.vcov().shape[0] == fs.coef_full.size
    with pytest.raises(PolarisComputationError, match="Vc"):
        fs.vcov(unconditional=True)


def test_a_by_smooth_beside_a_bare_one_needs_the_diagnostic_switch_under_select() -> None:
    formula = 'y ~ f + s(x, bs="cr", k=6) + s(x, bs="cr", k=6, by=f)'
    with pytest.raises(PolarisValidationError, match="select=True with a factor-by smooth"):
        gam(formula, _frame(), "gaussian", select=True)
    fit = gam(formula, _frame(), "gaussian", select=True, allow_unverified_select=True)
    assert fit.model.select and np.isfinite(fit.eta).all()


def test_the_package_names_are_the_adapters() -> None:
    for name in ("GamFit", "GamSummary", "ParsedFormula", "SmoothSummary", "gam", "parse_formula"):
        assert getattr(polaris_re.gam, name) is getattr(hgam_adapter, name)
    assert all(hasattr(polaris_re.gam, name) for name in polaris_re.gam.__all__)
    with pytest.raises(AttributeError, match="r_factor_levels"):
        polaris_re.gam.r_factor_levels  # noqa: B018


def _modules(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    return [node.module or ""] if isinstance(node, ast.ImportFrom) else []


def test_only_the_adapter_imports_hgam_and_only_two_callers_import_the_gam_package() -> None:
    """``THIRD_PARTY_NOTICES.md`` states the first half. The second keeps ``hgam`` optional and
    ``core`` free of ``polaris_re.gam``. In ``analytics`` one module may use it, and only inside a
    function, so that importing ``analytics`` never needs ``hgam`` (ADR-273)."""
    root = Path(polaris_re.__file__).parent
    gateway = "analytics/experience_hgam.py"
    hgam_importers, gam_importers = set(), set()
    for path in root.rglob("*.py"):
        where = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(path.read_text())):
            modules = _modules(node)
            if any(m == "hgam" or m.startswith("hgam.") for m in modules):
                hgam_importers.add(where)
            if any((m + ".").startswith("polaris_re.gam.") for m in modules):
                gam_importers.add(where if where.startswith("analytics/") else where.split("/")[0])
    assert hgam_importers == {"gam/hgam_adapter.py"}
    assert gam_importers == {"gam", "dashboard", gateway}

    at_import = [m for n in ast.parse((root / gateway).read_text()).body for m in _modules(n)]
    assert not [m for m in at_import if m.startswith("polaris_re.gam")]


# --- without the extra --------------------------------------------------------------------


def test_polaris_imports_without_hgam_and_the_adapter_says_how_to_install_it() -> None:
    code = (
        "import sys; sys.modules['hgam'] = None\n"
        "import polaris_re, polaris_re.gam, polaris_re.dashboard.views.experience_improvement\n"
        "train, new = polaris_re.gam.load_guide_example()\n"
        "for name in ('polaris_re.gam.hgam_adapter import gam', 'polaris_re.gam import gam'):\n"
        "    try:\n"
        "        exec('from ' + name)\n"
        "    except ImportError as exc:\n"
        "        print(exc)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.count("--extra hgam") == 2
