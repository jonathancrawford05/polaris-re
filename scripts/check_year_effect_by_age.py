"""Does a good or bad year hit older ages harder in the data on this machine (ADR-279)?

    uv run python scripts/check_year_effect_by_age.py --source ilec --cache-dir DIR

Takes the flags of ``scripts/experience_diligence.py``, builds the same cells and fits the default,
*slope*, whose year effect changes in a straight line with age, and the same model with one effect
for all ages, the default before ADR-279. Prints Markdown: how
large a year's effect is at each age, and what the extra term does to the rates and bands. It writes
no file. The output is a result on the data it read, so its licence decides where it may go.
"""

import contextlib
import io
import sys

import numpy as np
import polars as pl
from experience_diligence import main as run_harness

from polaris_re.analytics import experience_diligence
from polaris_re.analytics.experience_hgam import ImprovementFit, fit_improvement

AGES = np.array([45, 55, 65, 75, 85])


def harness_fits(argv: list[str]) -> tuple[ImprovementFit, ImprovementFit]:
    """The harness's fit without and with an effect that changes with age. Its report is kept off
    the screen."""
    kept: list[tuple[ImprovementFit, ImprovementFit]] = []

    def keep(cells: pl.DataFrame, **settings: object) -> ImprovementFit:
        same, slope = (
            fit_improvement(cells, year_effect_by_age=by_age, **settings)  # type: ignore[arg-type]
            for by_age in (False, True)
        )
        kept.append((same, slope))
        return slope

    experience_diligence.fit_improvement = keep  # type: ignore[attr-defined]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            status = run_harness(argv)
    finally:
        experience_diligence.fit_improvement = fit_improvement  # type: ignore[attr-defined]
    if status or not kept:
        raise SystemExit(status or "The harness fitted no model; leave out --model legacy.")
    return kept[0]


def main() -> None:
    same, slope = harness_fits(sys.argv[1:])
    if slope.year_effect_centre is None:
        raise SystemExit("Too few years or ages, so the year effect does not change with age.")
    years = list(same.year_effects())
    print(f"Years {years[0]} to {years[-1]}, {same.n_cells:,} cells.\n")

    def size(fit: ImprovementFit, age: int) -> float:
        return 100 * float(np.sqrt(np.mean(np.array(list(fit.year_effects(age).values())) ** 2)))

    print("Size of a year's effect, RMS over the years, in percent of deaths:\n")
    print(f"- the same at every age: {size(same, 75):.2f}")
    print("- slope: " + ", ".join(f"{size(slope, int(a)):.2f} at {a}" for a in AGES))
    print("\nAnnual improvement in percent, with its 95% band:\n")
    print("| age | period | same at every age | slope |")
    print("|---|---|---|---|")
    first, last = years[0], years[-1]
    middle = (first + last) // 2
    for start, end in ((last - 1, last), (first, middle), (middle, last)):
        both = [f.improvement_between(start, end, AGES) for f in (same, slope)]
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
