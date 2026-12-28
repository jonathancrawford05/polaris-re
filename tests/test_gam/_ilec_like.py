"""A made-up file in the shape of the SOA ILEC 2012-19 release. No licensed data, no real rate."""

from pathlib import Path

import numpy as np
import polars as pl


def write_ilec_like(
    path: Path,
    *,
    seed: int = 5,
    ages: range = range(30, 91),
    years: range = range(2014, 2016),
    bands: int = 3,
    share: float = 1.0,
) -> Path:
    """Every attained age by policy year 1 to 30, so that ``ti(age, duration)`` is full rank beside
    its main effects. With gaps, ``mgcv`` before 1.9-2 drops columns ``hgam`` keeps (ADR-270)."""
    rng = np.random.default_rng(seed)
    grid = np.meshgrid(
        np.array(ages), np.arange(1, 31), np.array(years), [0, 1], [0, 1, 2], np.arange(bands)
    )
    columns = [g.ravel() for g in grid]
    keep = (rng.random(columns[0].size) < share) & (columns[0] >= columns[1] - 1)
    age, duration, year, sex, smoker, band = (c[keep] for c in columns)
    issue = age - duration + 1
    exposure = np.exp(rng.normal(3.0, 1.2, age.size) - ((age - 52) / 30.0) ** 2)
    log_q = -7.6 + 0.085 * (age - 40) - 0.7 * np.exp(-duration / 5.0) - 0.2 * sex - 0.05 * band
    log_q += (smoker == 1) * (0.6 - 0.008 * (age - 45)) + (smoker == 2) * 0.12 * np.cos(age / 12)
    log_q += 0.01 * (age - 50) * np.exp(-duration / 4.0)
    size = age.size
    pl.DataFrame(
        {
            "Observation_Year": year,
            "Attained_Age": age,
            "Issue_Age": issue,
            "Duration": duration,
            "Sex": np.array(["Male", "Female"])[sex],
            "Smoker_Status": np.array(["NS", "S", "U"])[smoker],
            "Insurance_Plan": ["Term"] * size,
            "Face_Amount_Band": np.array(
                [f"{10 ** (b + 4)}-{10 ** (b + 5) - 1}" for b in range(9)]
            )[band],
            "Preferred_Class": ["NA"] * size,
            "Number_of_Pfd_Classes": ["NA"] * size,
            "Policies_Exposed": exposure,
            "Death_Count": rng.poisson(exposure * np.exp(log_q)),
            "Amount_Exposed": exposure * 5.0e4,
            "Death_Claim_Amount": np.zeros(size),
        }
    ).write_csv(path, separator="\t")
    return path
