#!/usr/bin/env python3
"""The ILEC trial on ``hgam``: ``gam`` (REML) against R's ``mgcv`` on real SOA ILEC 2012-19 cells.

Run by the maintainer on their own machine, following ``docs/RUNBOOK_gam_ilec_trial.md`` (ADR-270).
It repeats the October 2026 trial of the deleted engine
(``MEASUREMENT_gam_real_data_trial_ilec.md``) with the same formulas, cells and gates. By default it
runs the three cells that missed a gate then, and ``T1_mid`` as a control.

Each cell is fitted twice, by ``hgam`` through ``polaris_re.gam`` and by ``mgcv`` through
``gam_ilec_trial.R``, from the same aggregated cells and formula. ``mgcv`` then evaluates the model
once more at ``hgam``'s smoothing parameters. That last step is a diagnosis, not a gate: agreement
there says the two fit the same model and a miss came from where each search stopped.

The ILEC file and everything under ``--work`` hold licensed or derived data and stay on the machine.
``--out`` is the one file that may leave it, and :func:`check_output` refuses anything in it but the
sizes, timings, convergence flags and differences listed in :data:`SCHEMA`.

    uv run python scripts/gam_ilec_trial.py --ilec FILE --work DIR --out FILE [--cells S2_mid ...]
"""

import argparse
import json
import math
import os
import platform
import re
import resource
import subprocess
import sys
import time
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Final

import numpy as np
import polars as pl

from polaris_re.analytics.experience_contract import COUNT_MEASURES
from polaris_re.analytics.experience_loaders import ILEC_2012_19_COLUMN_MAP, load_ilec
from polaris_re.core.exceptions import PolarisValidationError
from polaris_re.core.verification import (
    ComparedQuantity,
    ComparisonProvenance,
    VerificationClaim,
    evidence_headline,
)

REPO: Final = Path(__file__).resolve().parent.parent
R_SCRIPT: Final = REPO / "scripts" / "gam_ilec_trial.R"
OCTOBER: Final = REPO / "docs" / "measurements" / "gam_real_data_trial_2026-10-15.json"
LOADER_CELLS: Final = "loader_cells.parquet"
EXPOSURE, DEATHS = COUNT_MEASURES

# The October gates, unchanged: ADR-221 (eta, edf), ADR-250 (standard errors) and the maintainer's
# scale-aware criterion (PLAN_gam_real_data_readiness.md, Q-R2e). Fixed before the first hgam run.
ETA_GATE: Final = 2.0e-2
EDF_GATE: Final = 1.0
SE_REL_GATE: Final = 2.0e-2
ETA_SCALED_GATE: Final = 0.1

DURATION_CAP: Final = 26
"""Policy years from this value up are one level of the numeric ``duration``."""


# --- the cells --------------------------------------------------------------------------------

_AGE_DURATION = (
    's(attained_age, bs="cr", k=13) + s(duration, bs="cr", k=6) '
    '+ ti(attained_age, duration, bs="cr", k=c(13, 6))'
)
_FACTORS = "face_band + smoker + face_band:smoker"
_BY_SMOKER = 's(attained_age, bs="cr", k=13, by=smoker)'
_OFFSET = "offset(log_exposure)"


@dataclass(frozen=True)
class Trial:
    """One October trial formula. All are Poisson with a log exposure offset."""

    formula: str
    select: bool = False
    drop_unknown_smoker: bool = False

    @property
    def factors(self) -> tuple[str, ...]:
        return ("face_band", "smoker") if "face_band" in self.formula else ()


_T3 = f"{_AGE_DURATION} + {_FACTORS} + {_BY_SMOKER}"
TRIALS: Final[dict[str, Trial]] = {
    "T1": Trial(f"deaths ~ {_AGE_DURATION} + {_OFFSET}"),
    "T2": Trial(f"deaths ~ {_AGE_DURATION} + {_FACTORS} + {_OFFSET}"),
    "T3a": Trial(f"deaths ~ {_T3} + {_OFFSET}"),
    "T3b": Trial(f"deaths ~ {_T3} + {_OFFSET}", select=True),
    "T3c": Trial(
        f'deaths ~ s(duration, bs="cr", k=6) + {_FACTORS} + {_BY_SMOKER} + {_OFFSET}', select=True
    ),
    "S2": Trial(f"deaths ~ {_T3} + {_OFFSET}", drop_unknown_smoker=True),
    "S3": Trial(f'deaths ~ {_T3} + s(issue_year, bs="cr", k=8) + {_OFFSET}'),
}
"""October's formulas, without ``S1``: some of its cells hold more deaths than exposure, which its
binomial response cannot represent."""

GRANULARITIES: Final[dict[str, tuple[str, ...]]] = {
    "coarse": ("attained_age", "calendar_year"),
    "mid": ("attained_age", "calendar_year", "duration_months", "sex", "smoker"),
}
"""October's cell keys, without ``full``: ``mgcv`` ran out of memory on six of its cells."""

CELLS: Final = tuple(f"{t}_{g}" for t in TRIALS for g in GRANULARITIES)
DEFAULT_CELLS: Final = ("T1_mid", "S2_mid", "S3_mid", "T3b_mid")
"""A quick control, then the three cells that missed a gate in October, shortest first."""


def cell_frame(loader_cells: pl.DataFrame, cell: str) -> pl.DataFrame:
    """Aggregate loader cells to ``cell``'s keys and add the columns its formula reads.

    The keys are October's: the granularity's own, plus whatever the formula needs. ``face_band``
    levels become ``B00, B01, ...`` so that no real label reaches a file or a message.
    """
    name, granularity = cell.split("_")
    trial = TRIALS[name]
    needed = ["duration_months", *(("smoker", "band") if trial.factors else ())]
    keys = list(dict.fromkeys([*GRANULARITIES[granularity], *needed]))
    frame = loader_cells
    if trial.drop_unknown_smoker:
        frame = frame.filter(pl.col("smoker") != "U")
    frame = (
        frame.with_columns(pl.col("duration_months").clip(upper_bound=(DURATION_CAP - 1) * 12))
        .group_by(keys)
        .agg(pl.col(EXPOSURE).sum().alias("exposure"), pl.col(DEATHS).sum().alias("deaths"))
        .filter(pl.col("exposure") > 0.0)
        .sort(keys)
        .with_columns(
            pl.col("attained_age", "deaths").cast(pl.Float64),
            pl.col("exposure").log().alias("log_exposure"),
            (pl.col("duration_months") / 12.0 + 1.0).alias("duration"),
        )
        .with_columns((pl.col("calendar_year") - pl.col("duration") + 1.0).alias("issue_year"))
    )
    if not trial.factors:
        return frame
    bands = sorted(frame["band"].cast(pl.String).unique().to_list())
    codes = [f"B{i:02d}" for i in range(len(bands))]
    smokers = sorted(frame["smoker"].cast(pl.String).unique().to_list())
    return frame.with_columns(
        pl.col("band")
        .cast(pl.String)
        .replace_strict(bands, codes, return_dtype=pl.Enum(codes))
        .alias("face_band"),
        pl.col("smoker").cast(pl.String).cast(pl.Enum(smokers)),
    ).drop("band")


def check_data_rules(cells: pl.DataFrame) -> None:
    """October's data rules, on loader cells. Messages carry counts, never values."""
    bad = cells.filter(
        pl.col("attained_age") != pl.col("issue_age") + pl.col("duration_months") // 12
    ).height
    if bad:
        raise PolarisValidationError(f"{bad} cells break attained age = issue age + duration - 1.")
    if set(cells["smoker"].unique().to_list()) - {"NS", "S", "U"}:
        raise PolarisValidationError("a smoker label is not NS, S or U.")
    if cells.filter((pl.col(EXPOSURE) <= 0.0) & (pl.col(DEATHS) != 0.0)).height:
        raise PolarisValidationError("cells with no exposure hold deaths.")


# --- the comparison ---------------------------------------------------------------------------

_HGAM = "polaris_re.gam.gam (hgam)"
_MGCV = 'mgcv::gam(method="REML")'
_MGCV_AT = "mgcv::gam at hgam's smoothing parameters"

CLAIM: Final = VerificationClaim(
    claim=(
        "hgam, through polaris_re.gam.gam, fits the trial formula by REML from the aggregated "
        'cells; mgcv fits the same formula by gam(method="REML") from the same cells; compared on '
        "the linear predictor, its standard error, the total and per-smooth edf and the smoothing "
        "parameters."
    ),
    quantities=(
        *(
            ComparedQuantity(
                quantity=quantity,
                left_producer=_HGAM,
                right_producer=_MGCV,
                provenance=ComparisonProvenance.INDEPENDENT,
            )
            for quantity in ("eta", "se", "edf_total", "term_edf", "log10_sp")
        ),
        # mgcv is handed hgam's smoothing parameters here, so by the mechanical test in
        # docs/VERIFICATION_STANDARD.md it is not an independent producer.
        *(
            ComparedQuantity(
                quantity=quantity,
                left_producer=_HGAM,
                right_producer=_MGCV_AT,
                provenance=ComparisonProvenance.ECHO,
            )
            for quantity in ("eta at hgam's sp", "se at hgam's sp")
        ),
        ComparedQuantity(
            quantity="REML score, hgam's sp minus mgcv's",
            left_producer=_MGCV_AT,
            right_producer=_MGCV,
            provenance=ComparisonProvenance.REFERENCE_INTERNAL,
        ),
    ),
)


def compare(
    hgam: Mapping[str, np.ndarray],
    hgam_smooths: Mapping[str, float],
    mgcv: Mapping[str, object],
    mgcv_at_hgam_sp: Mapping[str, object],
) -> dict[str, object]:
    """Reduce the fits to differences. Per-row values go in; none come out."""

    def distance(other: Mapping[str, object]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        eta = np.asarray(other["eta"], dtype=np.float64)
        se = np.asarray(other["se"], dtype=np.float64)
        if eta.shape != hgam["eta"].shape:
            raise PolarisValidationError("the two fits have different row counts.")
        return np.abs(hgam["eta"] - eta), se, np.abs(hgam["se"] - se) / se

    d_eta, se, d_se = distance(mgcv)
    at_eta, _, at_se = distance(mgcv_at_hgam_sp)
    smooths = {str(s["label"]): float(s["edf"]) for s in mgcv["smooths"]}  # type: ignore[attr-defined]
    if smooths.keys() != hgam_smooths.keys():
        raise PolarisValidationError("the two fits have different smooth terms.")
    log10_sp = np.asarray(mgcv["log10_sp"], dtype=np.float64)
    if log10_sp.shape != hgam["log10_sp"].shape:
        raise PolarisValidationError("the two fits have different numbers of smoothing parameters.")
    d_sp = np.abs(hgam["log10_sp"] - log10_sp)
    out: dict[str, object] = {
        "eta_max_abs": float(d_eta.max()),
        "eta_rms": float(np.sqrt(np.mean(d_eta**2))),
        "eta_scaled_max": float((d_eta / se).max()),
        "se_rel_max": float(d_se.max()),
        "edf_total_abs": abs(float(hgam["edf_total"]) - float(mgcv["edf_total"])),  # type: ignore[arg-type]
        "term_edf_max_abs": max(abs(edf - smooths[k]) for k, edf in hgam_smooths.items()),
        "log10_sp_max_abs": float(d_sp.max()),
    }
    out["gates_missed"] = [
        gate
        for gate, met in (
            ("eta", out["eta_max_abs"] < ETA_GATE),  # type: ignore[operator]
            ("eta_scaled", out["eta_scaled_max"] <= ETA_SCALED_GATE),  # type: ignore[operator]
            ("edf_total", out["edf_total_abs"] < EDF_GATE),  # type: ignore[operator]
            ("se", out["se_rel_max"] < SE_REL_GATE),  # type: ignore[operator]
        )
        if not met  # so a nan counts as a miss
    ]
    out["at_hgam_sp"] = {
        "eta_max_abs": float(at_eta.max()),
        "eta_scaled_max": float((at_eta / se).max()),
        "se_rel_max": float(at_se.max()),
        "reml_minus_mgcv_optimum": float(mgcv_at_hgam_sp["reml_score"])  # type: ignore[arg-type]
        - float(mgcv["reml_score"]),  # type: ignore[arg-type]
    }
    return out


# --- the output contract ----------------------------------------------------------------------

type Check = Callable[[object], bool]


def _number(v: object) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _flag(v: object) -> bool:
    return isinstance(v, bool)


def _text(pattern: str) -> Check:
    return lambda v: isinstance(v, str) and re.fullmatch(pattern, v) is not None


_VERSION = _text(r"\d+(\.\d+){1,3}")
_FIT: Final[dict[str, Check]] = {
    "converged": _flag,
    "iterations": _number,
    "n_coef": _number,
    "edf_total": _number,
    "fit_seconds": _number,
}
SCHEMA: Final[dict[str, object]] = {
    "schema": _text("gam_ilec_trial/1"),
    "claim": lambda v: v == CLAIM.claim,
    "polaris_commit": _text(r"[0-9a-f]{40}(-dirty)?|unknown"),
    "system": _text(r"(Darwin|Linux|Windows) [A-Za-z0-9_]{1,12}"),
    "versions": {k: _VERSION for k in ("hgam", "numpy", "scipy", "python", "r", "mgcv")},
    "cells": [
        {
            "cell": _text("|".join(CELLS)),
            "status": _text("fitted|failed"),
            "failed_step": _text("data|hgam|mgcv|mgcv_at_hgam_sp|compare"),
            "n_cells": _number,
            "n_smoothing_parameters": _number,
            "hgam": {**_FIT, "peak_rss_mb": _number, "rank_deficient": _flag},
            "mgcv": _FIT,
            "agreement": {
                **dict.fromkeys(
                    (
                        "eta_max_abs",
                        "eta_rms",
                        "eta_scaled_max",
                        "se_rel_max",
                        "edf_total_abs",
                        "term_edf_max_abs",
                        "log10_sp_max_abs",
                    ),
                    _number,
                ),
                "gates_missed": [_text("eta|eta_scaled|edf_total|se")],
                "at_hgam_sp": dict.fromkeys(
                    (
                        "eta_max_abs",
                        "eta_scaled_max",
                        "se_rel_max",
                        "reml_minus_mgcv_optimum",
                    ),
                    _number,
                ),
            },
        }
    ],
}
"""Everything the output may hold (PLAN_gam_real_data_readiness.md §3): no row, key, level,
exposure, death count, rate, coefficient or curve. No list is longer than :data:`CELLS`."""


def check_output(value: object, schema: object = SCHEMA, where: str = "output") -> None:
    """Raise :class:`PolarisValidationError` unless ``value`` fits :data:`SCHEMA`."""
    if isinstance(schema, dict):
        if not isinstance(value, dict) or not value.keys() <= schema.keys():
            raise PolarisValidationError(f"{where}: a key is not allowed in the output.")
        for key, item in value.items():
            check_output(item, schema[key], f"{where}.{key}")
    elif isinstance(schema, list):
        if not isinstance(value, list) or len(value) > len(CELLS):
            raise PolarisValidationError(f"{where}: not a short list.")
        for item in value:
            check_output(item, schema[0], where)
    elif not schema(value):  # type: ignore[operator]
        raise PolarisValidationError(f"{where}: the value is not allowed in the output.")


# --- running ----------------------------------------------------------------------------------


def _write_json(path: Path, value: object) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    part.replace(path)


def _hgam_dir(work: Path, cell: str) -> Path:
    """``hgam``'s results sit under its version, so a new release refits and ``mgcv``'s fit,
    the slow one, is kept."""
    return work / cell / f"hgam-{version('hgam')}"


def prepare(ilec: str, work: Path) -> None:
    cells = load_ilec(ilec, separator="\t", column_map=ILEC_2012_19_COLUMN_MAP)
    check_data_rules(cells)
    part = work / (LOADER_CELLS + ".part")
    cells.write_parquet(part)
    part.replace(work / LOADER_CELLS)


def write_cell(cell: str, work: Path) -> None:
    """The cell's data for each side, and the recipe they share."""
    trial = TRIALS[cell.split("_")[0]]
    frame = cell_frame(pl.read_parquet(work / LOADER_CELLS), cell)
    out = work / cell
    out.mkdir(exist_ok=True)
    frame.write_parquet(out / "cells.parquet")
    frame.write_csv(out / "cells.csv")
    _write_json(
        out / "spec.json",
        {
            "formula": trial.formula,
            "family": "poisson",
            "select": trial.select,
            "factors": {f: frame[f].cat.get_categories().to_list() for f in trial.factors},
            "n_cells": frame.height,
        },
    )


def fit_hgam(cell: str, work: Path) -> None:
    """Fit ``cell`` with ``hgam``. Reads the cells and the spec, and nothing ``mgcv`` produced."""
    from polaris_re.gam.hgam_adapter import gam  # needs the optional extra

    out = _hgam_dir(work, cell)
    out.mkdir(exist_ok=True)
    spec = json.loads((work / cell / "spec.json").read_text())
    frame = pl.read_parquet(work / cell / "cells.parquet")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        start = time.perf_counter()
        fit = gam(
            spec["formula"],
            frame,
            spec["family"],
            select=spec["select"],
            # T3b is refused otherwise. Measuring that refusal's reason on real data is its purpose.
            allow_unverified_select=cell.startswith("T3b"),
        )
        seconds = time.perf_counter() - start
    summary = fit.summary()
    eta, se = fit.predict(frame, se_fit=True)
    np.savez(out / "fit.npz", eta=eta, se=se, log10_sp=fit.log_lambda, edf_total=fit.edf_total)
    _write_json(out / "sp.json", {"log10_sp": fit.log_lambda.tolist()})
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    _write_json(
        out / "fit.json",
        {
            "smooths": {s.label: s.edf for s in summary.smooths},
            "result": {
                "converged": bool(fit.converged),
                "iterations": int(summary.n_iterations or 0),
                "n_coef": int(fit.coef.size),
                "edf_total": float(fit.edf_total),
                "fit_seconds": seconds,
                "peak_rss_mb": peak / (1024.0**2 if sys.platform == "darwin" else 1024.0),
                "rank_deficient": any("RankDeficiency" in w.category.__name__ for w in caught),
            },
        },
    )


ENVIRONMENT: Final = dict.fromkeys(
    ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"), "1"
)


def _step(command: list[str]) -> bool:
    """Run one step in its own process, so its memory is freed and its peak is its own. What it
    prints goes to the terminal only."""
    return subprocess.run(command, env={**os.environ, **ENVIRONMENT}).returncode == 0


def run_cell(work: Path, cell: str, rscript: str) -> dict[str, object]:
    """Every step of one cell that has no result yet, then the comparison."""
    here = [sys.executable, str(Path(__file__).resolve())]
    folder, hgam_dir = work / cell, _hgam_dir(work, cell)
    r = [rscript, str(R_SCRIPT), str(folder / "cells.csv"), str(folder / "spec.json")]
    at_sp = hgam_dir / "mgcv_at_hgam_sp.json"
    steps = (
        ("data", folder / "spec.json", [*here, "--step", "data", cell, str(work)]),
        ("hgam", hgam_dir / "fit.json", [*here, "--step", "hgam", cell, str(work)]),
        ("mgcv", folder / "mgcv.json", [*r, str(folder / "mgcv.json")]),
        ("mgcv_at_hgam_sp", at_sp, [*r, str(at_sp), str(hgam_dir / "sp.json")]),
    )
    for step, result, command in steps:
        if result.exists():
            continue
        print(f"{cell}: {step} ...", flush=True)
        if not _step(command) or not result.exists():
            print(f"{cell}: {step} FAILED; run the command again to retry it.", flush=True)
            return {"cell": cell, "status": "failed", "failed_step": step}
    hgam = json.loads((hgam_dir / "fit.json").read_text())
    mgcv = json.loads((folder / "mgcv.json").read_text())
    with np.load(hgam_dir / "fit.npz") as arrays:
        try:
            agreement = compare(dict(arrays), hgam["smooths"], mgcv, json.loads(at_sp.read_text()))
        except PolarisValidationError as exc:
            print(f"{cell}: comparison FAILED: {exc}", flush=True)
            return {"cell": cell, "status": "failed", "failed_step": "compare"}
    return {
        "cell": cell,
        "status": "fitted",
        "n_cells": json.loads((folder / "spec.json").read_text())["n_cells"],
        "n_smoothing_parameters": len(mgcv["log10_sp"]),
        "hgam": hgam["result"],
        "mgcv": {k: mgcv[k] for k in _FIT},
        "agreement": agreement,
    }


def _commit() -> str:
    """The commit that ran, or ``unknown`` without ``git`` or outside a checkout: hours of fits are
    not lost over it."""

    def git(*command: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(REPO), *command], capture_output=True, text=True, check=True
        )
        return done.stdout.strip()

    try:
        return git("rev-parse", "HEAD") + ("-dirty" if git("status", "--porcelain", "-uno") else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def report(output: Mapping[str, object]) -> str:
    """The terminal table: each cell beside the deleted engine's October reading of it."""
    october = {
        f"{r['formula']}_{r['granularity']}": r
        for r in json.loads(OCTOBER.read_text())["results"]
        if r["status"] == "fitted"
    }
    lines = [
        evidence_headline(CLAIM),
        "",
        "Largest differences from mgcv, with each gate:",
        f"{'':<20}{'eta<0.02':>10}{'eta/se<=.1':>11}{'edf<1':>10}{'se<0.02':>10}  gates missed",
    ]
    for r in output["cells"]:  # type: ignore[attr-defined]
        if r["status"] != "fitted":
            lines.append(f"{r['cell']:<11}failed at step: {r['failed_step']}")
            continue
        old, a = october[r["cell"]], r["agreement"]
        for engine, v, missed in (
            ("October", old["agreement"], None),
            ("hgam", a, ", ".join(a["gates_missed"]) or "none"),
        ):
            if missed is None:
                flags = ("eta", "edf", "se", "scaled")
                missed = ", ".join(f for f in flags if not v[f"{f}_gate_met"]) or "none"
            lines.append(
                f"{r['cell']:<11}{engine:<9}{v['eta_max_abs']:>10.1e}{v['eta_scaled_max']:>11.1e}"
                f"{v['edf_total_abs']:>10.1e}{v['se_rel_max']:>10.1e}  {missed}"
            )
        at = a["at_hgam_sp"]
        lines.append(
            f"{'':<11}same sp  {at['eta_max_abs']:>10.1e}{at['eta_scaled_max']:>11.1e}{'':>10}"
            f"{at['se_rel_max']:>10.1e}  mgcv's REML score there: "
            f"{at['reml_minus_mgcv_optimum']:+.1e} against its own optimum"
        )
        lines.append(
            f"{'':<11}seconds: hgam {r['hgam']['fit_seconds']:.0f}, "
            f"mgcv {r['mgcv']['fit_seconds']:.0f}"
        )
        if r["hgam"]["n_coef"] != r["mgcv"]["n_coef"]:
            lines.append(
                f"{'':<11}coefficients: hgam {r['hgam']['n_coef']}, mgcv {r['mgcv']['n_coef']}"
            )
        if r["n_cells"] != old["n_cells"]:
            lines.append(f"{'':<11}NOT October's data: the number of cells differs.")
    return "\n".join(lines)


def run(ilec: str, work: Path, out: Path, cells: list[str], rscript: str) -> int:
    if work.resolve().is_relative_to(REPO):
        raise SystemExit("--work must be outside the repository: it holds licensed data.")
    work.mkdir(parents=True, exist_ok=True)
    if not (work / LOADER_CELLS).exists():
        print("reading the ILEC file ...", flush=True)
        here = [sys.executable, str(Path(__file__).resolve())]
        if not _step([*here, "--step", "prepare", ilec, str(work)]):
            return 1
    results = [run_cell(work, cell, rscript) for cell in cells]
    versions = {k: version(k) for k in ("hgam", "numpy", "scipy")}
    versions["python"] = platform.python_version()
    done = [r["cell"] for r in results if r["status"] == "fitted"]
    if done:
        mgcv = json.loads((work / str(done[0]) / "mgcv.json").read_text())
        versions |= {"r": mgcv["r_version"], "mgcv": mgcv["mgcv_version"]}
    output = {
        "schema": "gam_ilec_trial/1",
        "claim": CLAIM.claim,
        "polaris_commit": _commit(),
        "system": f"{platform.system()} {platform.machine()}",
        "versions": versions,
        "cells": results,
    }
    check_output(output)
    _write_json(out, output)
    print(f"\n{report(output)}\n\nwrote {out}")
    return 0 if len(done) == len(results) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--ilec", help="ILEC_2012_19 - 20240429.txt")
    parser.add_argument("--work", type=Path, help="scratch folder outside the repository")
    parser.add_argument("--out", type=Path, help="the one file that may be shared")
    parser.add_argument(
        "--cells",
        nargs="+",
        default=list(DEFAULT_CELLS),
        choices=[*CELLS, "all"],
        metavar="CELL",
        help=f"any of {', '.join(CELLS)}, or all (default: {' '.join(DEFAULT_CELLS)})",
    )
    parser.add_argument("--rscript", default="Rscript", help="the Rscript that has mgcv")
    parser.add_argument("--step", nargs=3, help=argparse.SUPPRESS)  # one step, in a child process
    args = parser.parse_args(argv)
    if args.step:
        step, what, work = args.step
        {"prepare": prepare, "data": write_cell, "hgam": fit_hgam}[step](what, Path(work))
        return 0
    if not (args.ilec and args.work and args.out):
        parser.error("--ilec, --work and --out are required")
    cells = list(CELLS) if "all" in args.cells else list(dict.fromkeys(args.cells))
    return run(args.ilec, args.work, args.out, cells, args.rscript)


if __name__ == "__main__":
    sys.exit(main())
