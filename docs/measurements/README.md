# `docs/measurements/` — raw harness output

Files here are **generated verbatim and never hand-edited.** A re-run overwrites
them and the diff is the finding.

That is why they are separate from the `docs/MEASUREMENT_*.md` documents one level
up: those are *written readings* with interpretation, caveats and a verdict in
them. Keeping the two apart means re-running a harness produces a clean,
mechanical diff without disturbing prose that a human wrote.

## What is in here

| File | Produced by |
|---|---|
| `experience_gam_hmd_usa.{json,md}` | `--model legacy --source hmd --country USA --min-year 1990 --max-year 2019` |
| `experience_gam_hmd_gbrtenw.{json,md}` | `--model legacy --source hmd --country GBRTENW --min-year 1990 --max-year 2019` |
| `experience_gam_ilec.{json,md}` | `--model legacy --source ilec --year-df 3` |
| `experience_gam_ilec_duration_banded.{json,md}` | `--model legacy --source ilec --year-df 3 --duration-bands` |
| `experience_gam_ilec_duration_banded_quadratic.{json,md}` | `--model legacy --source ilec --year-df 2 --year-degree 2 --duration-bands` |
| `gam_real_data_trial_2026-10-15.json` | `scripts/gam_real_data_trial.py collect` after `all` (tier L; the script and the engine it ran were removed in ADR-269, last on main at `e0167e5`). Written reading: `docs/MEASUREMENT_gam_real_data_trial_ilec.md` |

The five experience reports are from the older model (`TensorMIModel`). `hgam` has been the
harness's default since ADR-277, so they need `--model legacy`; otherwise the harness refuses the
`--year-df` flags. That model is deprecated (ADR-280). While these reports are to stay repeatable, it
cannot be removed. Reports from `hgam` are not here yet: whether to commit them, above all ILEC's,
is the maintainer's decision (`../DATA_LICENSING.md` §5b, §5d).

The three ILEC runs are all kept **on purpose**; each pair's difference is itself a
finding. Pooled versus banded shows duration mix confounding the trend (ADR-182
amendment 4). Banded-cubic versus banded-quadratic shows that age 45's climb is
**invariant** to the calendar margin's flexibility, which retracted the stated
reason for distrusting it (ADR-184 amendment 2). The quadratic is the
better-specified fit — closer to SOA's own scale on both metrics, at equal
dispersion and one fewer parameter.

Read them alongside `docs/MEASUREMENT_experience_gam_hmd.md` and
`docs/MEASUREMENT_experience_gam_ilec.md`, which say what the numbers mean and
where they should not be trusted.

## The 95% bands in these files were checked on 2026-08-09, and they hold

Every `mi_lower` / `mi_upper` here is a delta-method interval, and until ADR-187 no
one had measured whether it covers at its nominal rate — it was 95% because that is
what the formula says. A 200-replicate simulation against a known truth puts it at
**95.7%–95.9%**, and the region that had been *expected* to fail — the death-poor
young end, where ADR-184 measured a 3.13-point swing in the point estimate — turns
out to be the best covered.

Two limits on that reassurance, both measured rather than assumed:

- It holds on truths the fitted basis can represent. On one it cannot, coverage falls
  to ~85% overall and **~67% at age 80+**. The bands protect against sampling noise,
  not against a mis-specified basis.
- It is a statement about the *interval*, not the point estimate. ADR-184's age-45
  finding is untouched.

## Attribution

The experience behind every number in this directory is somebody else's, obtained
by the maintainer under their own account and terms acceptance, and it is credited
here.

> **HMD.** Human Mortality Database. Max Planck Institute for Demographic Research
> (Germany), University of California, Berkeley (USA), and French Institute for
> Demographic Studies (France). Available at <https://www.mortality.org>.
> Data downloaded 3 August 2026, DOI: 10.4054/HMD.Countries.20260615.
> Series used: `Deaths_1x1.txt` / `Exposures_1x1.txt` for USA and GBRTENW,
> 1990–2019, ages 25–95, both sexes.

> **Society of Actuaries Research Institute**, Individual Life Experience
> Committee (ILEC). Individual life insurance mortality experience study, study
> years 2012–2019; dataset file `ILEC_2012_19 - 20240429.txt`. Available at
> <https://www.soa.org>. SOA's own `ExpDth_VBT2015*` expected deaths — on SOA's
> 2015 VBT basis — are what make the A/E level check independent rather than an
> identity.

Neither body has reviewed, approved or endorsed this analysis. The modelling
choices and any errors are ours.

Full provenance, the verified inventory of what these files do and do not contain,
and the **open** question of what the licences actually say are in
[`../DATA_LICENSING.md`](../DATA_LICENSING.md).

## What is committed here, and what never is

**Findings, not data** — Design Anchor 6.

These reports carry aggregate summary statistics: a fitted improvement surface at
five reference ages, fit diagnostics, and book-level totals. The two ILEC reports
additionally carry **A/E by calendar year — 8 rows, with absolute actual and
expected death counts** — which is the most data-derived thing committed anywhere
here and is called out as such rather than folded into "aggregates". They carry
input file **basenames and byte sizes**, never paths, never cells, and never a row
of source data. `../DATA_LICENSING.md` §1 is the exhaustive inventory.

**What must never be committed**, and never has been:

- the HMD `Deaths_1x1.txt` / `Exposures_1x1.txt` files;
- the ILEC flat file, at any resolution;
- **the grouped cell table** — 126,223 rows keyed by
  `(attained_age, calendar_year, sex, smoker, uw_class, duration_months)` with
  exposure and deaths is not a finding, it is the dataset at a coarser grain, and
  it would let someone reproduce most analyses without obtaining the original.
  Row count is not the test; substitutability is.

That is the conduct. Whether it is *sufficient* under the two sets of terms is a
separate question, and the answers are not symmetric:

- **SOA** — read 2026-08-07, and **restrictive**. No dataset-specific licence
  exists; the site-wide Terms of Use permit only "personal or other
  non-commercial, educational purposes", prohibit public **or** commercial
  reproduction and distribution, bar derivative works, and offer **prior written
  permission** as the route to anything else. That permission has been drafted and
  not yet sought a reply. Publishing findings in a public repository engages the
  *public* hook today — this is not a risk that begins if the project ever
  commercialises. `../DATA_LICENSING.md` §3 quotes the clauses and §5 records the
  maintainer's position and what would change it.
- **HMD** — read 2026-08-08, and **permissive**. HMD's own estimates are
  **CC BY 4.0**: derivatives and commercial use are both permitted, and the only
  condition is attribution. The series used here are from the `STATS` output
  bundle, so they are estimates rather than Input Database material — which is the
  tier that *does* carry a no-commercial-gain restriction. **The attribution is
  complete** in HMD's prescribed form — name, all three institutions, URL, access
  date and version DOI (`../DATA_LICENSING.md` §2a).

If a derived artefact is ever wanted for distribution, the right one is a **model
output** — a fitted `MortalityImprovement` scale via
`MISurface.to_mortality_improvement()`. That is our model, not a redistribution of
somebody's data.

## Reproducing them

The reports carry no timestamps and no paths, and floats are rounded to 12
significant digits so multithreaded-BLAS jitter in the delta-method band cannot
produce a spurious diff (see `REPORT_SIGNIFICANT_DIGITS`).

**They are not byte-for-byte reproducible, and the earlier claim that they were is
withdrawn.** Rounding cannot be tie-free: every cutoff has values sitting within
1 ulp of it, and a parallel sum reassociated across runs flips which way those
round. Observed 2026-08-08 on a control re-run — `dropped_exposure_share` moved
`9.17073903863e-05` → `...64e-05` while every fitted quantity was bit-identical.

What holds is the useful part: **a re-run agrees to rounding, not to the last
digit.** Until 2026-12-29 this paragraph said that the surface, the bands, the
dispersion and the verdict reproduce exactly. A re-run of all five on the
maintainer's machine that day, at `a326ac5`, showed that to be too strong: some
improvement rates and bands moved in their last digits too, by at most 3e-11.
Compare a re-run with a numeric diff, not `cmp`.

Acquisition and the exact commands are in
`docs/RUNBOOK_experience_data_acquisition.md` §3.
