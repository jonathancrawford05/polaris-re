"""The experience models on ``hgam`` (ADR-273, ADR-274): closed-form recovery, and the checks
``hgam`` does not make itself. The measurements on random draws are
``scripts/gam_improvement_sizes.py`` and ``scripts/gam_effect_sizes.py``."""

import dataclasses
import subprocess
import sys
from statistics import NormalDist

import numpy as np
import polars as pl
import pytest

import polaris_re.gam.hgam_adapter as adapter
from polaris_re.analytics.experience_contract import MISurface, project_to_long_term
from polaris_re.analytics.experience_gam import BayesianTensorMIModel, ExperienceGAM
from polaris_re.analytics.experience_hgam import (
    YEAR_EFFECT,
    YEAR_EFFECT_SLOPE,
    ImprovementFit,
    SplineSizes,
    fit_effects,
    fit_improvement,
)
from polaris_re.core.exceptions import PolarisComputationError, PolarisValidationError

# For a test of a deprecated model (ADR-280). pyproject.toml fails any other test that builds one.
OLDER_MODEL = pytest.mark.filterwarnings("ignore:.*ADR-280:DeprecationWarning")

AGES = np.arange(45, 66)
YEARS = np.arange(2008, 2018)
SMALL = SplineSizes(age=6, year=4, interaction=(4, 4), duration=4)


def _step(age: np.ndarray) -> np.ndarray:
    """``-log(1 - MI)``: a straight line in age, which no penalty touches, so REML can hold it."""
    return 0.020 - 0.0004 * (age - 45.0)


def _cells(ages: np.ndarray = AGES, years: np.ndarray = YEARS) -> pl.DataFrame:
    """Expected deaths, without noise, under the improvement ``_step``."""
    age, year = (g.ravel().astype(np.float64) for g in np.meshgrid(ages, years, indexing="ij"))
    q_base = 0.004 * np.exp(0.08 * (age - 45.0))
    lives = np.full(age.size, 5.0e4, dtype=np.float64)
    deaths = lives * q_base * np.exp(-_step(age) * (year - float(years.min())))
    return pl.DataFrame(
        {
            "attained_age": age.astype(np.int64),
            "calendar_year": year.astype(np.int64),
            "central_exposure": lives,
            "death_count": deaths,
            "amount_exposed": lives * 1.0e3,
            "death_amount": deaths * 1.0e3,
            "q_base": q_base,
        }
    )


def _with_bands(effect: float = 0.4) -> pl.DataFrame:
    """Three bands stored as the numbers 1, 2 and 10; only band 2 has a different level."""
    return pl.concat(
        [
            _cells().with_columns(
                band=pl.lit(b, dtype=pl.Int64),
                death_count=pl.col("death_count") * (np.exp(effect) if b == 2 else 1.0),
            )
            for b in (1, 2, 10)
        ]
    )


@pytest.mark.parametrize("sizes", [None, SplineSizes(8, 5, (5, 5), 5)])
def test_recovers_a_known_improvement(sizes: SplineSizes | None) -> None:
    surface = fit_improvement(_cells(), sizes=sizes).improvement_surface()
    assert isinstance(surface, MISurface)
    assert surface.ages.tolist() == AGES.tolist() and surface.years.tolist() == YEARS[1:].tolist()
    truth = np.repeat(1.0 - np.exp(-_step(AGES.astype(np.float64)))[:, None], 9, axis=1)
    np.testing.assert_allclose(surface.mi_grid, truth, atol=1e-8)
    assert np.all((surface.mi_lower < truth) & (truth < surface.mi_upper))


def test_without_the_interaction_improvement_is_the_same_at_every_age() -> None:
    fitted = fit_improvement(_cells(), age_varying=False)
    assert "ti(" not in fitted.formula
    mi = fitted.improvement_surface().mi_grid
    np.testing.assert_allclose(mi, np.broadcast_to(mi[:1], mi.shape), atol=1e-12)


def test_a_numeric_factor_is_categorical() -> None:
    fitted = fit_improvement(_with_bands(), sizes=SMALL)
    assert fitted.factors == ["band"]
    assert fitted.fit.factor_levels["band"] == ("1", "2", "10")
    names = list(fitted.fit.parametric_names)
    effects = dict(zip(names, fitted.fit.coef_full[: len(names)], strict=True))
    band = {k: v for k, v in effects.items() if k.startswith("band")}
    np.testing.assert_allclose(sorted(band.values()), [0.0, 0.4], atol=1e-8)


def test_the_age_grid_has_no_gaps_and_makes_a_custom_scale() -> None:
    cells = _cells().filter(pl.col("attained_age") != 50)
    surface = fit_improvement(cells, sizes=SMALL).improvement_surface()
    assert surface.ages.tolist() == AGES.tolist()
    assert np.all(np.isfinite(surface.mi_grid))
    q = np.full(AGES.size, 0.01, dtype=np.float64)
    improved = surface.to_mortality_improvement().apply_improvement(q, AGES.astype(np.int32), 2009)
    np.testing.assert_allclose(improved, q * (1.0 - surface.mi_grid[:, 0]), rtol=1e-12)


def test_sizes_are_capped_by_the_data() -> None:
    fitted = fit_improvement(_cells(years=np.arange(2010, 2014)))
    assert 's(calendar_year, bs="cr", k=4)' in fitted.formula
    assert "k=c(12, 4)" in fitted.formula


def test_two_years_are_a_straight_line() -> None:
    fitted = fit_improvement(_cells(years=np.array([2010, 2011])))
    assert "+ calendar_year +" in fitted.formula and "ti(" not in fitted.formula
    surface = fitted.improvement_surface()
    assert surface.years.tolist() == [2011] and np.all(surface.mi_grid > 0.0)


def test_duration_enters_in_years_and_does_not_move_the_surface() -> None:
    cells = pl.concat(
        [
            _cells().with_columns(
                duration_months=pl.lit(12 * d, dtype=pl.Int64),
                death_count=pl.col("death_count") * np.exp(0.05 * d),
            )
            for d in range(1, 6)
        ]
    )
    fitted = fit_improvement(cells, sizes=SMALL)
    assert 's(duration_years, bs="cr", k=4)' in fitted.formula
    truth = 1.0 - np.exp(-_step(AGES.astype(np.float64)))
    np.testing.assert_allclose(fitted.improvement_surface().mi_grid[:, 0], truth, atol=1e-8)


def test_overdispersion_widens_the_band() -> None:
    rng = np.random.default_rng(5)
    cells = _cells().with_columns(
        death_count=pl.col("death_count") * pl.Series(rng.gamma(4.0, 0.25, AGES.size * YEARS.size))
    )
    # Without the year effect, which a plain Poisson fit uses to explain part of this noise.
    poisson, scaled = (
        fit_improvement(cells, sizes=SMALL, year_effect=False, overdispersion=on)
        for on in (False, True)
    )
    assert not poisson.overdispersion_applied and scaled.overdispersion_applied
    assert scaled.dispersion > 5.0
    narrow, wide = (fit.improvement_surface() for fit in (poisson, scaled))
    assert np.mean(wide.mi_upper - wide.mi_lower) > np.mean(narrow.mi_upper - narrow.mi_lower)


def test_the_default_widens_its_band_when_counts_vary_more_than_poisson() -> None:
    """On the default model, year effects included. The band is at least 7 times as wide for the
    seeds 5 to 12."""
    rng = np.random.default_rng(5)
    deaths = _cells()["death_count"]
    poisson = pl.Series(rng.poisson(deaths.to_numpy()).astype(np.float64))
    varied = deaths * pl.Series(rng.gamma(4.0, 0.25, AGES.size * YEARS.size))
    narrow, wide = (
        fit_improvement(_cells().with_columns(death_count=d), sizes=SMALL).improvement_surface()
        for d in (poisson, varied)
    )
    assert np.mean(wide.mi_upper - wide.mi_lower) > 3.0 * np.mean(narrow.mi_upper - narrow.mi_lower)


@pytest.mark.parametrize("fit", [fit_improvement, fit_effects])
def test_counts_have_their_scale_estimated_only_when_they_vary_more_than_poisson(fit) -> None:  # type: ignore[no-untyped-def]
    rng = np.random.default_rng(7)
    noise = pl.Series(rng.gamma(4.0, 0.25, AGES.size * YEARS.size))
    varied = _cells().with_columns(death_count=pl.col("death_count") * noise)
    by_default, estimated = fit(varied), fit(varied, overdispersion=True)
    assert by_default.overdispersion_applied and by_default.dispersion > 5.0
    np.testing.assert_array_equal(by_default.fit.coef_full, estimated.fit.coef_full)

    smooth = fit(_cells())  # expected deaths, so a dispersion of about 0
    assert not smooth.overdispersion_applied and smooth.dispersion < 1.0


def test_the_amount_basis_reads_its_own_columns_and_estimates_the_scale() -> None:
    rng = np.random.default_rng(6)
    noise = pl.Series(rng.gamma(400.0, 1.0 / 400.0, AGES.size * YEARS.size))
    cells = _cells().with_columns(death_amount=pl.col("death_amount") * noise)
    fitted = fit_improvement(cells.drop("death_count", "central_exposure"), basis="amount")
    assert fitted.formula.startswith("death_amount ~") and fitted.overdispersion_applied


# --- actual over expected by feature --------------------------------------------------------------


def _effect_cells() -> pl.DataFrame:
    """Without noise: ``log(A/E)`` is a line in age and in duration, plus 0.3 for smokers. ``sex``
    has as many cells at each level, and no effect."""
    age, duration, sex, smoker = (
        g.ravel() for g in np.meshgrid(AGES, np.arange(1, 9), [0, 1], [0, 1, 1], indexing="ij")
    )
    q_base = 0.004 * np.exp(0.08 * (age - 45.0))
    log_ae = 0.01 * (age - 55.0) - 0.05 * duration + 0.3 * smoker
    return pl.DataFrame(
        {
            "attained_age": age,
            "duration_months": 12 * duration,
            "sex": np.where(sex == 1, "M", "F"),
            "smoker": np.where(smoker == 1, "S", "NS"),
            "central_exposure": np.full(age.shape, 5.0e4, dtype=np.float64),
            "death_count": 5.0e4 * q_base * np.exp(log_ae),
            "q_base": q_base,
        }
    )


def test_effects_recover_known_multipliers() -> None:
    fitted = fit_effects(_effect_cells())
    assert fitted.smooth_features == ["attained_age", "duration_years"]
    assert fitted.factors == ["sex", "smoker"]
    # Smokers have twice the cells. Durations 1 to 8 have their median at 4.5, ages 45 to 65 at 55.
    assert fitted.reference == {
        "attained_age": 55.0,
        "duration_years": 4.5,
        "sex": "F",
        "smoker": "S",
    }
    effects = fitted.all_effects(grid_points=21)
    age = effects.filter(pl.col("feature") == "attained_age")
    assert age["x_value"].to_list() == AGES.tolist() and age["x"][0] == "45"
    truth = np.exp(0.01 * (AGES - 55.0) - 0.05 * 4.5 + 0.3)
    np.testing.assert_allclose(age["multiplier"], truth, rtol=1e-8)
    duration = effects.filter(pl.col("feature") == "duration_years")
    x = duration["x_value"].to_numpy()
    np.testing.assert_allclose(duration["multiplier"], np.exp(-0.05 * x + 0.3), rtol=1e-8)
    levels = effects.filter(pl.col("term_type") == "factor")
    assert levels["x"].to_list() == ["F", "M", "NS", "S"] and levels["x_value"].null_count() == 4
    np.testing.assert_allclose(levels["multiplier"], [1.0, 1.0, np.exp(-0.3), 1.0], rtol=1e-8)
    band = (levels["upper"] - levels["lower"]).to_list()
    assert band[0] == 0.0 and band[3] == 0.0 and band[1] > 0.0 and band[2] > 0.0


@OLDER_MODEL
def test_effects_match_the_older_models_layout() -> None:
    cells = _effect_cells()
    old, new = ExperienceGAM(cells).fit().all_effects(), fit_effects(cells).all_effects()
    assert new.schema == old.schema
    keys = ["feature", "term_type", "x", "x_value"]
    assert new.select(keys).equals(old.select(keys))


def test_equally_common_levels_give_the_first_as_reference() -> None:
    cells = _effect_cells()
    for seed in range(5):
        shuffled = cells.sample(fraction=1.0, shuffle=True, seed=seed)
        assert fit_effects(shuffled, sizes=SMALL).reference["sex"] == "F"


def test_effects_need_no_calendar_year() -> None:
    fitted = fit_effects(_cells().drop("calendar_year"), sizes=SMALL)
    assert fitted.smooth_features == ["attained_age"] and "calendar" not in fitted.formula


@pytest.mark.parametrize("change", [lambda c: c.drop("q_base"), lambda c: c.head(0)])
def test_bad_cells_are_refused_for_effects(change) -> None:
    with pytest.raises(PolarisValidationError):
        fit_effects(change(_effect_cells()))


# --- what the older model refused, and ``hgam`` would not ---------------------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda c: c.drop("q_base"), "missing required columns"),
        (lambda c: c.head(0), "empty"),
        (lambda c: c.filter(pl.col("calendar_year") == 2010), "more than one distinct"),
        (lambda c: c.with_columns(q_base=pl.lit(1.2)), "must lie in"),
        (lambda c: c.with_columns(q_base=pl.lit(float("nan"))), "must lie in"),
        (lambda c: c.with_columns(central_exposure=pl.lit(0.0)), "positive exposure"),
        (
            lambda c: c.with_columns(
                q_base=pl.col("q_base") * 0.99 ** (pl.col("calendar_year") - 2008)
            ),
            "looks generational",
        ),
    ],
)
def test_bad_cells_are_refused(change, message: str) -> None:
    with pytest.raises(PolarisValidationError, match=message):
        fit_improvement(change(_cells()))


def test_a_moving_base_can_be_allowed() -> None:
    cells = _cells().with_columns(
        q_base=pl.col("q_base") * 0.99 ** (pl.col("calendar_year") - 2008)
    )
    surface = fit_improvement(cells, allow_generational_base=True).improvement_surface()
    residual = 1.0 - np.exp(-_step(AGES.astype(np.float64))) / 0.99
    np.testing.assert_allclose(surface.mi_grid[:, 0], residual, atol=1e-8)


def test_unknown_basis_and_gapped_years_are_refused() -> None:
    with pytest.raises(PolarisValidationError, match="basis"):
        fit_improvement(_cells(), basis="lives")
    fitted = fit_improvement(_cells(), sizes=SMALL)
    for years in ([2010], [2010, 2012]):
        with pytest.raises(PolarisValidationError, match="consecutive"):
            fitted.improvement_surface(years=np.array(years))


def test_an_unconverged_fit_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    real = adapter.gam
    monkeypatch.setattr(
        adapter, "gam", lambda *a, **k: dataclasses.replace(real(*a, **k), converged=False)
    )
    with pytest.raises(PolarisComputationError, match="did not converge"):
        fit_improvement(_cells(), sizes=SMALL)


def test_the_module_imports_without_hgam() -> None:
    code = (
        "import sys; sys.modules['hgam'] = None\n"
        "from polaris_re.analytics import experience_hgam\n"
        "try:\n    from polaris_re.gam import hgam_adapter\n"
        "except ImportError as e:\n    assert '--extra hgam' in str(e)\n"
        "else:\n    raise SystemExit(1)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


# --- good and bad years (ADR-278, ADR-279) ------------------------------------------------------


def _cells_with_good_and_bad_years() -> tuple[pl.DataFrame, np.ndarray]:
    """``_cells`` over 20 years, with every year's deaths moved at all ages alike, by up to 2%."""
    years = np.arange(2000, 2020)
    shift = 0.01 * np.random.default_rng(3).standard_normal(years.size)
    cells = _cells(years=years)
    moved = pl.Series(np.tile(np.exp(shift), AGES.size))
    return cells.with_columns(
        death_count=pl.col("death_count") * moved * 20.0,
        central_exposure=pl.col("central_exposure") * 20.0,
    ), shift


def test_a_bad_year_is_not_read_as_a_change_in_the_trend() -> None:
    cells, shift = _cells_with_good_and_bad_years()
    target = 1.0 - np.exp(-_step(AGES.astype(np.float64)))[:, None]

    def error(year_effect: bool) -> float:
        surface = fit_improvement(cells, year_effect=year_effect).improvement_surface()
        return float(np.sqrt(np.mean((surface.mi_grid - target) ** 2)))

    fitted = fit_improvement(cells)
    assert fitted.year_effect
    assert error(True) < 0.002 and error(False) > 2.0 * error(True)
    # The years it sets aside are the ones that were moved, but for a straight line in time,
    # which belongs to the trend.
    effects = np.array(list(fitted.year_effects().values()))
    time = np.arange(shift.size, dtype=np.float64)
    straight = np.polyval(np.polyfit(time, shift, 1), time)
    assert list(fitted.year_effects()) == list(range(2000, 2020))
    assert np.corrcoef(effects, shift - straight)[0, 1] > 0.95


def test_a_year_that_is_worse_at_older_ages_is_not_read_as_trend_there() -> None:
    """Each year's effect is 0 at age 45 and grows from there in a straight line."""
    years = np.arange(2000, 2020)
    shift = 0.01 * np.random.default_rng(3).standard_normal(years.size)
    by_age = np.outer((AGES - 45.0) / 10.0, shift)
    cells = _cells(years=years).with_columns(
        death_count=pl.col("death_count") * 20.0 * pl.Series(np.exp(by_age.ravel())),
        central_exposure=pl.col("central_exposure") * 20.0,
    )
    target = 1.0 - np.exp(-_step(AGES.astype(np.float64)))[:, None]

    def error(fitted: ImprovementFit) -> float:
        return float(np.sqrt(np.mean((fitted.improvement_surface().mi_grid - target) ** 2)))

    default, same = fit_improvement(cells), fit_improvement(cells, year_effect_by_age=False)
    assert error(default) < 0.002 and error(same) > 1.5 * error(default)

    # The effect at each age is the one that was put in, but for a straight line in time.
    time = np.arange(shift.size, dtype=np.float64)
    away = shift - np.polyval(np.polyfit(time, shift, 1), time)
    for age, size in ((45, 0.0), (55, 1.0), (65, 2.0)):
        effects = np.array(list(default.year_effects(age).values()))
        assert np.sqrt(np.mean((effects - size * away) ** 2)) < 0.002
    # With no age given, it is the effect at the average age at death.
    assert default.year_effect_centre is not None
    average = np.average(cells["attained_age"], weights=cells["death_count"])
    assert default.year_effect_centre == pytest.approx(average)
    assert default.year_effects() == default.year_effects(default.year_effect_centre)
    # One effect for all ages has no age to be given at.
    assert same.year_effect_centre is None and same.year_effects(45) == same.year_effects(65)


def test_the_year_effect_drops_out_of_the_improvement_at_every_age() -> None:
    """Moving a year's whole effect, at every age, leaves the improvement as it was."""
    fitted = fit_improvement(_cells_with_good_and_bad_years()[0])
    before = fitted.improvement_surface().mi_grid
    for label in (YEAR_EFFECT, YEAR_EFFECT_SLOPE):
        block = next(b for b in fitted.fit.design["term_blocks"] if b["label"] == label)
        fitted.fit.coef_full[block["start"] : block["end"]] += 0.5
    np.testing.assert_allclose(fitted.improvement_surface().mi_grid, before, atol=1e-12)


def test_one_trend_for_all_ages_has_one_year_effect_for_all_ages() -> None:
    fitted = fit_improvement(_cells(), age_varying=False)
    assert fitted.year_effect and fitted.year_effect_centre is None
    assert "age_slope" not in fitted.formula


def test_a_limit_below_3_is_refused_and_not_read_as_no_limit() -> None:
    assert SplineSizes.limited() == SplineSizes()
    assert SplineSizes.limited(age=3, year=3, duration=3) == SplineSizes(3, 3, (3, 3), 3)
    for limit in ("age", "year", "duration"):
        with pytest.raises(PolarisValidationError, match=f"limit on {limit} must be 3 or more"):
            SplineSizes.limited(**{limit: 0})


def test_cells_without_deaths_are_refused() -> None:
    with pytest.raises(PolarisValidationError, match="no deaths"):
        fit_improvement(_cells().with_columns(death_count=pl.lit(0.0)))


def test_two_years_are_fitted_without_a_year_effect() -> None:
    """A line through two years leaves nothing to tell a bad year by."""
    two = fit_improvement(_cells(years=np.array([2010, 2011])))
    three = fit_improvement(_cells(years=np.arange(2010, 2013)))
    assert not two.year_effect and two.year_effects() == {} and "year_effect" not in two.formula
    assert two.year_effect_centre is None and "age_slope" not in two.formula
    assert three.year_effect and len(three.year_effects()) == 3
    assert three.year_effect_centre is not None


# --- the forward projection (ADR-276) -----------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "weights"),
    [
        ("cosine", [(2 + 2**0.5) / 4, 0.5, (2 - 2**0.5) / 4, 0.0, 0.0]),
        ("linear", [0.75, 0.5, 0.25, 0.0, 0.0]),
        ("immediate", [0.0, 0.0, 0.0, 0.0, 0.0]),
    ],
)
def test_the_projection_follows_its_closed_form(method: str, weights: list[float]) -> None:
    """Weights worked out by hand for a period of 4 years; 1.959964 is the 95% normal quantile."""
    start, error = np.array([0.03, -0.01]), np.array([0.002, 0.005])
    projection = project_to_long_term(
        np.array([50, 51]),
        2020,
        start,
        error,
        horizon_years=5,
        long_term_rate=0.01,
        convergence_period=4,
        method=method,
    )
    grid = 0.01 + np.outer(start - 0.01, weights)
    half = 1.959963984540054 * np.outer(error, weights)
    np.testing.assert_array_equal(projection.years, [2021, 2022, 2023, 2024, 2025])
    np.testing.assert_allclose(projection.mi_grid, grid, atol=1e-15)
    np.testing.assert_allclose(projection.mi_lower, grid - half, atol=1e-15)
    np.testing.assert_allclose(projection.mi_upper, grid + half, atol=1e-15)


@pytest.mark.parametrize("method", ["cosine", "linear", "immediate"])
@OLDER_MODEL
def test_the_older_model_projects_from_its_last_step_and_its_error(method: str) -> None:
    """The formula is shared. What the older model adds is the starting rate and its error."""
    fit = BayesianTensorMIModel(_cells()).fit()
    last = fit.improvement_surface(years=YEARS[-2:])
    z = NormalDist().inv_cdf(0.975)
    # The older band is on the log scale: the error of MI is exp(d) times that of d.
    se = (1.0 - last.mi_grid) * (np.log1p(-last.mi_lower) - np.log1p(-last.mi_upper)) / (2.0 * z)
    settings = {"horizon_years": 25, "long_term_rate": 0.012, "convergence_period": 20}
    projection = fit.project_improvement(**settings, method=method)
    expected = project_to_long_term(
        last.ages, int(YEARS[-1]), last.mi_grid[:, 0], se[:, 0], **settings, method=method
    )
    np.testing.assert_array_equal(projection.years, expected.years)
    for name in ("mi_grid", "mi_lower", "mi_upper"):
        np.testing.assert_allclose(getattr(projection, name), getattr(expected, name), atol=1e-13)


def test_the_projection_starts_at_the_last_fitted_step_and_ends_at_the_long_term_rate() -> None:
    fit = fit_improvement(_cells())
    projection = fit.project_improvement(12, 0.004, convergence_period=10)
    last = fit.improvement_surface().mi_grid[:, -1]
    np.testing.assert_allclose(projection.initial_mi, last, atol=1e-12)
    weight = 0.5 * (1.0 + np.cos(np.pi * 3 / 10))
    np.testing.assert_allclose(projection.mi_grid[:, 2], 0.004 + weight * (last - 0.004))
    np.testing.assert_allclose(projection.mi_grid[:, 9:], 0.004)
    width = projection.mi_upper - projection.mi_lower
    assert np.all(np.diff(width[:, :10], axis=1) < 0.0) and np.allclose(width[:, 9:], 0.0)
    assert projection.years[0] == YEARS[-1] + 1
    scale = projection.to_mortality_improvement()
    assert scale.custom_ultimate_rate == pytest.approx(0.004)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"horizon_years": 0}, "must be >= 1"),
        ({"convergence_period": 0}, "must be >= 1"),
        ({"method": "other"}, "method must be one of"),
        ({"long_term_rate": 1.0}, "must be < 1"),
        ({"confidence_level": 1.0}, "between 0 and 1"),
    ],
)
def test_bad_projection_settings_are_refused(change: dict[str, float], message: str) -> None:
    settings = {"horizon_years": 5, "long_term_rate": 0.01} | change
    with pytest.raises(PolarisValidationError, match=message):
        project_to_long_term(np.array([50]), 2020, np.array([0.02]), np.array([0.001]), **settings)
