"""The guide's worked example: the guide, the notebook, the data and the refusals agree.

Own-criterion checks (not parity): the guide's code blocks run in order as written, the notebook's
cells run, and every construct the guide lists as refused is refused.
"""

import importlib.util
import re
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from polaris_re.core.exceptions import PolarisValidationError
from polaris_re.gam import GUIDE_FAMILY, GUIDE_FORMULA, gam, load_guide_example

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / "docs" / "GAM_USER_GUIDE.md").read_text()


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def example_fit():
    train, new = load_guide_example()
    return gam(GUIDE_FORMULA, train, GUIDE_FAMILY), train, new


def test_the_guide_code_blocks_run_in_order() -> None:
    blocks = re.findall(r"```python\n(.*?)```", GUIDE, flags=re.S)
    assert len(blocks) >= 4
    scope: dict[str, object] = {}
    for block in blocks:
        exec(compile(block, "<GAM_USER_GUIDE.md>", "exec"), scope)


def test_the_notebook_code_cells_run() -> None:
    builder = _load_script("build_gam_preview_notebook")
    scope: dict[str, object] = {}
    for source in builder.code_cells():
        exec(compile(source, "<notebook>", "exec"), scope)


def test_the_example_data_are_the_documented_shape() -> None:
    train, new = load_guide_example()
    assert train.shape == (800, 5) and new.shape == (60, 4)
    assert train.columns == ["deaths", "age", "duration", "sex", "log_exposure"]
    assert new.columns == ["age", "duration", "sex", "log_exposure"]
    assert float((train["deaths"] > 0).mean()) > 0.9  # counts carry signal (cf. ADR-253)
    # held-out rows sit strictly inside the training range: no extrapolation in the example
    assert new["age"].min() > train["age"].min() and new["age"].max() < train["age"].max()
    assert set(new["sex"].unique()) <= set(train["sex"].unique())


def test_the_guide_never_claims_general_compatibility() -> None:
    assert "**not** a complete `mgcv`" in GUIDE
    for line in GUIDE.splitlines():
        if "mgcv-compatible" in line.lower() or "mgcv compatible" in line.lower():
            assert "not" in line.lower(), f"unqualified compatibility claim: {line!r}"


# Every construct the guide's §5 lists as refused, with a call that must refuse it.
_REFUSALS: dict[str, tuple[str, dict[str, object]]] = {
    "`log(x)`": ("deaths ~ log(age)", {}),
    "`poly(x, 2)`": ("deaths ~ poly(age, 2)", {}),
    "`a*b`": ("deaths ~ sex*age", {}),
    "`s(x, z)`": ("deaths ~ s(age, duration)", {}),
    '`bs="gp"`': ('deaths ~ s(age, bs="gp")', {}),
    "`sp=`": ('deaths ~ s(age, bs="cr", sp=1)', {}),
    "`fx=`": ('deaths ~ s(age, bs="cr", fx=TRUE)', {}),
    "`select=True` with a factor-`by` smooth AND another smooth": (
        'deaths ~ sex + s(age, bs="cr") + s(age, by=sex, bs="cr")',
        {"select": True},
    ),
}


@pytest.mark.parametrize("construct", sorted(_REFUSALS))
def test_every_refusal_in_the_guide_table_is_listed_and_refused(construct: str) -> None:
    assert construct in GUIDE, f"{construct!r} is not in the guide's refusal table"
    train, _ = load_guide_example()
    formula, kwargs = _REFUSALS[construct]
    with pytest.raises(PolarisValidationError):
        gam(formula, train, "quasipoisson", **kwargs)  # type: ignore[arg-type]


def test_the_supported_equivalent_of_a_refused_form_is_accepted() -> None:
    """The guide's advice for the rank-deficient form is checked too."""
    train, _ = load_guide_example()
    fit = gam(
        'deaths ~ offset(log_exposure) + sex + s(age, by=sex, bs="cr", k=6)', train, "poisson"
    )
    assert fit.converged and not fit.pivoted_columns


def test_the_rank_deficient_form_is_in_the_guide_and_fitted_with_a_pivot() -> None:
    assert "`s(x) + s(x, by=f)` (with or without `f`)" in GUIDE.split("## 6.")[0]
    train, _ = load_guide_example()
    with pytest.warns(UserWarning, match="redundant direction"):
        fit = gam(
            'deaths ~ offset(log_exposure) + s(age, bs="cr", k=6) + s(age, by=sex, bs="cr", k=6)',
            train,
            "poisson",
        )
    assert fit.converged and len(fit.pivoted_columns) == 1


def test_predict_with_se_is_internally_consistent(example_fit) -> None:
    """Own-criterion (not parity): se.fit on the response scale is the delta method
    ``mu * se_link`` for a log link, and Vc >= Vp row-wise."""
    fit, _, new = example_fit
    link, se = fit.predict(new, "link", se_fit=True)
    mu, se_mu = fit.predict(new, "response", se_fit=True)
    _, se_c = fit.predict(new, "link", se_fit=True, unconditional=True)
    np.testing.assert_allclose(mu, np.exp(link), rtol=1e-12)
    np.testing.assert_allclose(se_mu, mu * se, rtol=1e-10)
    assert np.all(se_c >= se * (1 - 1e-12))


def test_the_summary_carries_what_the_guide_says_it_does(example_fit) -> None:
    fit, train, _ = example_fit
    text = str(fit.summary())
    for needle in ("edf", "log10(sp)", "scale est.", "REML score", "Deviance explained"):
        assert needle in text
    assert f"n = {len(train)}" in text


def test_the_guide_example_converges_in_bam_and_agrees_with_gam(example_fit) -> None:
    """MEASUREMENT, one package against itself: ``bam`` bins covariates, so it is only near."""
    fit, train, _ = example_fit
    big = gam(GUIDE_FORMULA, train, GUIDE_FAMILY, method="fREML", discrete=True)
    assert fit.converged and big.converged
    np.testing.assert_allclose(big.eta, fit.eta, atol=0.05)


def test_the_example_data_loads_with_polars_only() -> None:
    train, _ = load_guide_example()
    assert isinstance(train, pl.DataFrame)
