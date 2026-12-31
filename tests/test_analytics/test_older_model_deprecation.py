"""The older experience models warn, name their replacement, and still work (ADR-280)."""

import importlib.util
import warnings
from collections.abc import Callable
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from typer.testing import CliRunner

from polaris_re.analytics.experience_diligence import run_diligence
from polaris_re.analytics.experience_gam import (
    BayesianTensorMIModel,
    ExperienceGAM,
    HierarchicalMIModel,
    TensorMIModel,
)
from polaris_re.analytics.experience_hgam import fit_effects, fit_improvement
from polaris_re.analytics.experience_oracle import build_oracle_case
from polaris_re.cli import app
from polaris_re.core.exceptions import PolarisValidationError

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "experience_diligence.py"

# Recorded by pytest.warns or by _older_warnings, instead of failing as pyproject.toml has it.
pytestmark = pytest.mark.filterwarnings("default:.*ADR-280:DeprecationWarning")


def _cells() -> pl.DataFrame:
    ages, years = np.arange(50, 62), np.arange(2010, 2018)
    q = 0.004 * 1.09 ** (ages - 50.0)
    rows = [
        (int(a), int(y), s, q[i], 1e5, 1e5 * q[i] * 0.985 ** (y - 2010) * m)
        for i, a in enumerate(ages)
        for y in years
        for s, m in (("a", 0.9), ("b", 1.1))
    ]
    names = ["attained_age", "calendar_year", "segment", "q_base", "central_exposure"]
    return pl.DataFrame(rows, schema=[*names, "death_count"], orient="row")


def _older_warnings(caught: list[warnings.WarningMessage]) -> list[warnings.WarningMessage]:
    return [w for w in caught if "ADR-280" in str(w.message)]


@pytest.mark.parametrize(
    ("build", "name", "instead"),
    [
        (ExperienceGAM, "ExperienceGAM", "Use fit_effects"),
        (TensorMIModel, "TensorMIModel", "Use fit_improvement"),
        (BayesianTensorMIModel, "BayesianTensorMIModel", "Use fit_improvement"),
        (HierarchicalMIModel, "HierarchicalMIModel", "No function replaces it"),
    ],
)
def test_each_model_warns_once_and_points_at_the_caller(
    build: Callable[[pl.DataFrame], object], name: str, instead: str
) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        build(_cells())
    (warning,) = _older_warnings(caught)
    assert warning.category is DeprecationWarning
    assert str(warning.message).startswith(f"{name} is deprecated") and instead in str(
        warning.message
    )
    assert warning.filename == __file__


def test_the_r_check_and_the_table_export_warn(tmp_path: Path) -> None:
    with pytest.warns(DeprecationWarning, match="^build_oracle_case is deprecated"):
        build_oracle_case()
    fit = ExperienceGAM(_cells()).fit()
    with pytest.warns(DeprecationWarning, match="export_to_mortality_csv is deprecated"):
        fit.export_to_mortality_csv(tmp_path / "t.csv", np.array([50, 51]), np.array([0.01, 0.01]))


def test_the_replacements_do_not_warn() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fit_effects(_cells()).all_effects()
        fit_improvement(_cells()).project_improvement(5, 0.01)
    assert not _older_warnings(caught)


@pytest.mark.parametrize(
    ("command", "flags", "named"),
    [
        ("improvement", ["--model", "legacy"], "--model legacy fits an older model"),
        ("improvement", ["--bayesian"], "--bayesian fits an older model"),
        ("fit", ["--model", "legacy"], "--model legacy fits an older model"),
        ("improvement", [], None),
        ("fit", [], None),
    ],
)
def test_the_commands_say_so_only_for_an_older_model(
    tmp_path: Path, command: str, flags: list[str], named: str | None
) -> None:
    """On the console: Python hides a DeprecationWarning that a library's own code causes."""
    cells = tmp_path / "cells.csv"
    _cells().write_csv(cells)
    result = CliRunner().invoke(app, ["experience", command, "-e", str(cells), *flags])
    assert result.exit_code == 0, result.output
    output = " ".join(result.output.split())
    assert ("ADR-280" in output) is (named is not None)
    assert named is None or named in output


def test_the_harness_warns_for_the_older_model_before_it_reads_data(tmp_path: Path) -> None:
    with (
        pytest.warns(DeprecationWarning, match="^model='legacy' is deprecated"),
        pytest.raises(PolarisValidationError),
    ):
        run_diligence(source="hmd", model="legacy", cache_dir=tmp_path)


def test_the_harness_script_shows_that_warning_on_stderr() -> None:
    """A script's own warnings are shown by default, so ``main`` has to be the caller it names."""
    spec = importlib.util.spec_from_file_location("experience_diligence_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    with pytest.warns(DeprecationWarning, match="^model='legacy'") as caught:
        script.main(["--source", "hmd", "--model", "legacy", "--cache-dir", "/nonexistent"])
    assert caught[0].filename == str(SCRIPT)
