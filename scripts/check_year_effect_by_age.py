"""Does a good or bad year hit older ages harder in the data on this machine (ADR-279)?

    uv run python scripts/check_year_effect_by_age.py --source ilec --cache-dir DIR

Takes the flags of ``scripts/experience_diligence.py``, builds the same cells and fits the default
model and *slope*, whose year effect also changes in a straight line with age. Prints Markdown: how
large a year's effect is at each age, and what the extra term does to the rates and bands. It writes
no file. The output is a result on the data it read, so its licence decides where it may go.
"""

import contextlib
import io
import sys

import numpy as np
import polars as pl
from experience_diligence import main as run_harness
from gam_year_effect_by_age import SLOPE, by_age

from polaris_re.analytics import experience_diligence
from polaris_re.analytics.experience_hgam import ImprovementFit, fit_improvement

AGES = np.array([45, 55, 65, 75, 85])


def harness_fit(argv: list[str]) -> tuple[pl.DataFrame, ImprovementFit]:
    """The cells and the fit of the harness, with its report kept off the screen."""
    kept: list[tuple[pl.DataFrame, ImprovementFit]] = []

    def keep(cells: pl.DataFrame, **settings: object) -> ImprovementFit:
        fit = fit_improvement(cells, **settings)  # type: ignore[arg-type]
        kept.append((cells, fit))
        return fit

    experience_diligence.fit_improvement = keep  # type: ignore[attr-defined]
    with contextlib.redirect_stdout(io.StringIO()):
        status = run_harness(argv)
    if status or not kept:
        raise SystemExit(status or "The harness fitted no model; leave out --model legacy.")
    return kept[0]


def effects(fit: ImprovementFit, label: str) -> np.ndarray:
    block = next(b for b in fit.fit.design["term_blocks"] if b["label"] == label)
    return fit.fit.coef_full[block["start"] : block["end"]]


def main() -> None:
    cells, default = harness_fit(sys.argv[1:])
    if not default.year_effect:
        raise SystemExit("Fewer than three years, so the model has no year effect.")
    # ``by_age`` needs the deaths under this name; the measure is the one that was fitted.
    deaths = "death_count" if default.basis == "count" else "death_amount"
    slope = by_age(default, cells.with_columns(death_count=pl.col(deaths)), SLOPE)
    centre = float((cells["attained_age"] * cells[deaths]).sum()) / float(cells[deaths].sum())
    shared, tilt = (
        effects(slope, "s(year_effect)"),
        effects(slope, "s(year_effect):age_slope"),
    )
    years = list(default.year_effects())
    by = shared + ((AGES - centre) / 10.0)[:, None] * tilt
    print(f"Years {years[0]} to {years[-1]}, {default.n_cells:,} cells.\n")
    size = 100 * np.sqrt(np.mean(effects(default, "s(year_effect)") ** 2))
    print("Size of a year's effect, RMS over the years, in percent of deaths:\n")
    print(f"- default, every age: {size:.2f}")
    print(
        "- slope: "
        + ", ".join(
            f"{100 * np.sqrt(np.mean(e**2)):.2f} at {a}" for a, e in zip(AGES, by, strict=True)
        )
    )
    print("\nAnnual improvement in percent, with its 95% band:\n")
    print("| age | period | default | slope |")
    print("|---|---|---|---|")
    first, last = years[0], years[-1]
    middle = (first + last) // 2
    for start, end in ((last - 1, last), (first, middle), (middle, last)):
        both = [f.improvement_between(start, end, AGES) for f in (default, slope)]
        for i, age in enumerate(AGES):
            row = [
                " to ".join(
                    f"{100 * (1 - (1 - x[i, 0]) ** (1 / (end - start))):.2f}"
                    for x in (s.mi_grid, s.mi_lower, s.mi_upper)
                ).replace(" to ", " (", 1)
                + ")"
                for s in both
            ]
            print(f"| {age} | {start} to {end} | " + " | ".join(row) + " |")


if __name__ == "__main__":
    main()
