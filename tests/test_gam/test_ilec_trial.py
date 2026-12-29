"""``scripts/gam_ilec_trial.py`` (ADR-270) on made-up data: the output contract, the cells, the
comparison, and whole runs with a stand-in for R and, where R is installed, with ``mgcv``."""

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import polars as pl
import pytest

from polaris_re.analytics.experience_loaders import ILEC_2012_19_COLUMN_MAP, load_ilec
from polaris_re.core.exceptions import PolarisValidationError

ROOT = Path(__file__).resolve().parents[2]


def _r_has_mgcv() -> bool:
    """Whether ``Rscript`` is on the path and loads the two packages the trial's R script uses."""
    rscript = shutil.which("Rscript")
    if rscript is None:
        return False
    try:
        done = subprocess.run(
            [rscript, "-e", "library(mgcv); library(jsonlite)"],
            capture_output=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


t = _load("gam_ilec_trial", ROOT / "scripts" / "gam_ilec_trial.py")
write_ilec_like = _load("_ilec_like", Path(__file__).with_name("_ilec_like.py")).write_ilec_like


@pytest.fixture(scope="module")
def ilec(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path: Path = write_ilec_like(tmp_path_factory.mktemp("ilec") / "ilec.txt", bands=2, share=0.5)
    return path


@pytest.fixture(scope="module")
def loader_cells(ilec: Path) -> pl.DataFrame:
    return load_ilec(ilec, separator="\t", column_map=ILEC_2012_19_COLUMN_MAP)


# --- the cells --------------------------------------------------------------------------------


def test_the_defaults_are_the_cells_that_missed_a_gate_in_october_and_a_control() -> None:
    october = json.loads(t.OCTOBER.read_text())["results"]
    fitted = {f"{r['formula']}_{r['granularity']}": r for r in october if r["status"] == "fitted"}
    missed = {c for c, r in fitted.items() if not r["agreement"]["all_gates_met"]}
    assert set(t.DEFAULT_CELLS) == missed | {"T1_mid"}
    assert set(t.CELLS) <= fitted.keys()  # so every cell has a reading to stand beside


@pytest.mark.parametrize("cell", ["T1_mid", "T2_coarse", "S2_mid", "S3_mid"])
def test_a_cell_keeps_every_death_and_all_exposure(loader_cells: pl.DataFrame, cell: str) -> None:
    frame = t.cell_frame(loader_cells, cell)
    kept = loader_cells
    if cell == "S2_mid":
        kept = loader_cells.filter(pl.col("smoker") != "U")
        assert frame["smoker"].cat.get_categories().to_list() == ["NS", "S"]
    assert frame["deaths"].sum() == kept[t.DEATHS].sum()
    np.testing.assert_allclose(frame["exposure"].sum(), kept[t.EXPOSURE].sum())
    assert frame["duration"].min() == 1.0 and frame["duration"].max() == t.DURATION_CAP
    if cell != "T1_mid":
        assert frame["face_band"].cat.get_categories().to_list() == ["B00", "B01"]


def test_the_data_rules_stop_a_bad_file_and_quote_no_value(loader_cells: pl.DataFrame) -> None:
    t.check_data_rules(loader_cells)
    for bad in (
        loader_cells.with_columns(pl.col("attained_age") + 1),
        loader_cells.with_columns(pl.lit("secret").alias("smoker")),
        loader_cells.with_columns(pl.lit(0.0).alias(t.EXPOSURE)),
    ):
        with pytest.raises(PolarisValidationError) as caught:
            t.check_data_rules(bad)
        assert "secret" not in str(caught.value)


# --- the comparison ---------------------------------------------------------------------------


def _fits(eta_shift: float = 0.0, se_factor: float = 1.0) -> tuple[dict, dict, dict]:
    eta, se = np.array([-5.0, -4.0, -3.0]), np.array([0.5, 0.4, 0.5])
    hgam = {
        "eta": eta + np.array([0.0, eta_shift, 0.0]),
        "se": se * se_factor,
        "log10_sp": np.array([1.0, 2.0]),
        "edf_total": np.array(6.0),
    }
    mgcv = {
        "eta": eta.tolist(),
        "se": se.tolist(),
        "edf_total": 6.5,
        "smooths": [{"label": "s(x)", "edf": 5.5}],
        "log10_sp": [1.0, 2.25],
        "reml_score": 100.0,
    }
    return hgam, mgcv, {**mgcv, "eta": hgam["eta"].tolist(), "reml_score": 100.5}


def test_the_differences_are_the_ones_named() -> None:
    hgam, mgcv, at = _fits(0.01, 1.01)
    got = t.compare(hgam, {"s(x)": 5.0}, mgcv, at)
    want = {
        "eta_max_abs": 0.01,
        "eta_rms": 0.01 / 3**0.5,
        "eta_scaled_max": 0.025,
        "se_rel_max": 0.01,
        "edf_total_abs": 0.5,
        "term_edf_max_abs": 0.5,
        "log10_sp_max_abs": 0.25,
    }
    for key, value in want.items():
        np.testing.assert_allclose(got[key], value, rtol=1e-9)
    assert got["gates_missed"] == []
    assert got["at_hgam_sp"]["eta_max_abs"] == 0.0
    np.testing.assert_allclose(got["at_hgam_sp"]["reml_minus_mgcv_optimum"], 0.5)


@pytest.mark.parametrize(
    ("eta_shift", "se_factor", "missed"),
    [
        (0.03, 1.0, ["eta"]),
        (0.05, 1.0, ["eta", "eta_scaled"]),
        (0.0, 1.03, ["se"]),
        (float("nan"), 1.0, ["eta", "eta_scaled"]),
    ],
)
def test_a_gate_is_missed_above_its_limit(
    eta_shift: float, se_factor: float, missed: list[str]
) -> None:
    hgam, mgcv, at = _fits(eta_shift, se_factor)
    assert t.compare(hgam, {"s(x)": 5.0}, mgcv, at)["gates_missed"] == missed


def test_fits_of_different_models_are_not_compared() -> None:
    hgam, mgcv, at = _fits()
    with pytest.raises(PolarisValidationError, match="smooth terms"):
        t.compare(hgam, {"s(z)": 5.0}, mgcv, at)
    with pytest.raises(PolarisValidationError, match="row counts"):
        t.compare(hgam, {"s(x)": 5.0}, {**mgcv, "eta": [1.0], "se": [1.0]}, at)
    with pytest.raises(PolarisValidationError, match="smoothing parameters"):
        t.compare(hgam, {"s(x)": 5.0}, {**mgcv, "log10_sp": [1.0, 2.0, 3.0]}, at)


# --- whole runs, and the output contract ------------------------------------------------------

STAND_IN = """#!{python}
# Stands in for Rscript: returns hgam's own fit, moved by a known amount. It is not mgcv.
import json, pathlib, sys
import numpy as np
script, cells, spec, out, *sp = sys.argv[1:]
folder = pathlib.Path(cells).parent
if (folder.parent / "break_r").exists():
    sys.exit("stand-in failure")
fit = np.load(next(folder.glob("hgam-*/fit.npz")))
meta = json.loads(next(folder.glob("hgam-*/fit.json")).read_text())
pathlib.Path(out).write_text(json.dumps({{
    "r_version": "4.6.1", "mgcv_version": "1.9.4",
    "eta": (fit["eta"] + (0.0 if sp else 1e-3)).tolist(), "se": fit["se"].tolist(),
    "edf_total": float(fit["edf_total"]), "log10_sp": fit["log10_sp"].tolist(),
    "smooths": [{{"label": k, "edf": v}} for k, v in meta["smooths"].items()],
    "reml_score": 1.0, "n_coef": 78, "converged": True, "iterations": 5, "fit_seconds": 1.0,
}}))
"""


def _run(ilec: Path, work: Path, rscript: str, *cells: str) -> tuple[int, dict]:
    out = work.parent / "out.json"
    argv = ["--ilec", str(ilec), "--work", str(work), "--out", str(out), "--rscript", rscript]
    code = t.main([*argv, "--cells", *cells])
    return code, json.loads(out.read_text())


@pytest.fixture(scope="module")
def stand_in_run(ilec: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str, dict]:
    folder = tmp_path_factory.mktemp("run")
    rscript = folder / "Rscript"
    rscript.write_text(STAND_IN.format(python=sys.executable))
    rscript.chmod(0o755)
    work = folder / "work"
    work.mkdir()
    (work / "break_r").touch()
    code, out = _run(ilec, work, str(rscript), "T1_coarse")
    assert code == 1
    assert out["cells"] == [{"cell": "T1_coarse", "status": "failed", "failed_step": "mgcv"}]
    (work / "break_r").unlink()
    fitted = work / "T1_coarse" / f"hgam-{t.version('hgam')}" / "fit.json"
    before = fitted.stat().st_mtime_ns
    code, out = _run(ilec, work, str(rscript), "T1_coarse")
    assert code == 0
    assert fitted.stat().st_mtime_ns == before  # a finished step is not run again
    return work, str(rscript), out


def test_a_failed_cell_is_retried_from_where_it_stopped(stand_in_run: tuple) -> None:
    cell = stand_in_run[2]["cells"][0]
    assert cell["status"] == "fitted" and cell["hgam"]["n_coef"] == 78
    np.testing.assert_allclose(cell["agreement"]["eta_max_abs"], 1e-3, rtol=1e-6)
    assert cell["agreement"]["at_hgam_sp"]["eta_max_abs"] == 0.0


def test_the_report_sets_each_cell_beside_octobers_reading(stand_in_run: tuple) -> None:
    text = t.report(stand_in_run[2])
    assert "NOT parity" in text  # the ADR-193 headline
    assert "October" in text and "NOT October's data" in text


@pytest.mark.parametrize(
    "change",
    [
        lambda o: o.update(rows=[1.0]),
        lambda o: o["cells"][0].update(cell="25000-49999"),
        lambda o: o["cells"][0].update(failed_step="level 'NS' not seen"),
        lambda o: o["cells"][0]["hgam"].update(coefficients=[0.1]),
        lambda o: o["cells"][0]["agreement"].update(eta_rms=[0.1, 0.2]),
        lambda o: o["cells"][0]["agreement"].update(eta_rms=float("nan")),
        lambda o: o["cells"][0]["agreement"].update(gates_missed=["smoker"]),
        lambda o: o.update(cells=o["cells"] * 100),
        lambda o: o["versions"].update(r="R 4.6.1 on Jonathan's Mac"),
        lambda o: o.update(claim="deaths rose"),
    ],
)
def test_the_output_refuses_anything_not_listed(stand_in_run: tuple, change) -> None:
    out = copy.deepcopy(stand_in_run[2])
    t.check_output(out)
    change(out)
    with pytest.raises(PolarisValidationError):
        t.check_output(out)


def test_a_machine_without_git_still_gets_its_output(
    stand_in_run: tuple, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert t._commit() == "unknown"
    t.check_output({**stand_in_run[2], "polaris_commit": "unknown"})


def test_the_scratch_folder_must_be_outside_the_repository(ilec: Path) -> None:
    with pytest.raises(SystemExit, match="outside the repository"):
        t.main(["--ilec", str(ilec), "--work", str(ROOT / "scratch"), "--out", "x.json"])
    assert not (ROOT / "scratch").exists()


@pytest.mark.slow
@pytest.mark.skipif(not _r_has_mgcv(), reason="R with mgcv and jsonlite not installed")
def test_hgam_agrees_with_mgcv_on_made_up_cells(ilec: Path, tmp_path: Path) -> None:
    code, out = _run(ilec, tmp_path / "work", "Rscript", "T1_coarse", "T3c_coarse")
    assert code == 0
    for cell in out["cells"]:
        assert cell["agreement"]["gates_missed"] == []
        assert cell["agreement"]["eta_scaled_max"] < 1e-4
        assert cell["agreement"]["at_hgam_sp"]["eta_scaled_max"] < 1e-6
