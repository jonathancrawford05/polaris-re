# Continuation: GAM in the dashboard

**Plan:** `docs/PLAN_gam_dashboard.md` · **ADR:** ADR-262 · **Routine:** `docs/ROUTINE_MGCV_PARITY.md`
**Created:** 2026-10-22 (epic start + D1 in one session, as the pointer directed).
**Status:** **IN PROGRESS. D1 merged; D2 IMPLEMENTED 2026-11-07, awaiting merge and confirmation.** D3 is not started; its release condition is the maintainer's written go after D2 (PLAN §4).

| slice | status |
|---|---|
| D1 fit and display, read-only | implemented (ADR-262): section in the experience-improvement page; cost model `polaris_re.gam.cost_model`; tests `tests/test_gam/test_cost_model.py`, `tests/test_dashboard/test_gam_fit_section.py` |
| D2 HGAM-driven effects and improvement surface | IMPLEMENTED 2026-11-07 (ADR-263, checkpoints 1-6): `polaris_re/gam/effects.py`; tests `tests/test_gam/test_effects.py`, `test_improvement_truth.py`, `tests/test_dashboard/test_gam_fit_section.py`; report `scripts/gam_d2_truth_report.py`. Awaiting merge and the maintainer's confirmation of ADR-263 on the D2 PR |
| D3 CLI / MCP / API | PARKED 2026-11-08 (maintainer; ADR-264). The epic continues in `PLAN_gam_dashboard_stabilise_retire.md` |

**Merged-state note:** D1's DoD memory item stays PARTLY MET (gam peak RSS measured on one real cell only).

## Maintainer questions
1. **ANSWERED 2026-11-07 (PR #277 comment, tier L, one cell, one machine, MEASUREMENT): T1_mid (109,158 rows, ~78 coef) gam predicted 19.0 s (band 9.1-39.8) vs 13.5 s actual (page) / 13.48 s (headless); bam 0.3 s (0.1-0.7) vs 0.31 s; edf_total 62.68 vs 62.676, converged. Inside both bands; the model was fitted on this machine, so it is not a check elsewhere. The page also logged `slogdet` divide-by-zero/overflow warnings (fit converged); see the harvest.** *(Original question:)* Maintainer run of the cost model. The model is fitted on your M4 timings, but nothing has confirmed its predictions on a fresh fit there. *Recommended:* run the page on one ILEC `mid` cell with each engine and tell me predicted vs actual; I would record it (tier L) and widen the band if it misses.
2. **ANSWERED 2026-11-07: true partial effects, in D2.** (Was:) Profiles vs partial effects. D1 shows link profiles with others held at median/reference. *Recommended:* keep for D1; decide partial effects (and `ti`/`by` terms) when you specify D2.
3. **Corrected fact:** R2 did record `gam` peak RSS, but only as a process high-water (upper bound). See ADR-262.

**Tier-L readings, 2026-11-07 (PR #277 comments; maintainer M4, 24 GB, 1 thread; MEASUREMENT, own criterion, one machine).** All six fits inside the stated bands; every gam fit converged and logged `slogdet` divide-by-zero/overflow warnings (the bam path logged none). Caveats: the T2 subsamples reuse a formula the model was fitted on, so they test row count more than formula novelty; the T2_full bam memory (6.82 GB) is inside the band but at its low edge (the model over-predicts, the safe direction); the gam 12x memory assumption held on the one cell with a measured peak (T1_mid: 530 MB measured vs about 0.8 GB at 78 coefficients; the comment's "~12 coefficients / 0.3 GB" looks mislabelled).

| cell | engine | rows | predicted (band) | actual | peak RSS (actual) |
|---|---|---:|---|---|---|
| T1_mid | gam | 109,158 | 19.0 s (9.1-39.8) | 13.5 s | 530.5 MB (script) |
| T2_coarse subsample | gam | 300,000 | 1.7 min (47.5 s-3.5 min) | 70.9 s | not measured |
| T2_coarse subsample | gam (extrapolated, flagged) | 15,000 | 4.3 s (2.0-9.0) | 2.7 s | not measured |
| T1_mid | bam | 109,158 | 0.3 s (0.1-0.7) | 0.31 s | not measured |
| T2_coarse subsample | bam | 300,000 | 1.0 s (0.5-2.3) | 1.4 s | not measured |
| T2_full | bam | 3,015,224 | 16.0 s (7.1-36.0) | 16.35 s | 6.82 GB vs 8.5 +/- 1.9 GB predicted |

4. **D2 (new, 2026-11-07).** Truth recovery passed every pre-registered bound on the first run (ADR-263 amendment 1). Two items need you: (i) confirm ADR-263 (PROPOSED -> ACCEPTED) on the D2 PR; (ii) run the page on one real ILEC cell with the new default formula (`ti` + `log_expected` offset) and say whether the surface and its band width look sane at the sparse edges (the open design risk). *Recommended:* one `mid` cell, `gam`, then the same with `bam`, and tell me the band widths at the youngest/oldest ages. Not done and recorded: the `amount` basis is not wired into the HGAM section.

## Open limits
`estimate_n_coef` is checked on one synthetic fit only. The sandbox memory sweep is off-range. `bam` has no `summary()` / `reml_score`.

D2: `slogdet` divide-by-zero warnings on the `gam` path (PRODUCT_DIRECTION 2026-11-07 follow-up) are still unexamined; the surface is trusted only as far as the truth-recovery draws (smooth bilinear truth, 496 cells, count data) show. `bam`'s `Vp` for a contrast was checked on 3 seeds only.

## 2026-11-08 - D2 merged; epic redirected (ADR-264 ACCEPTED)
D2 merged as PR #279 (UX batch #281 merged after it). Real-data runs on aggregated ILEC cells (tier L, MEASUREMENT) found basis saturation, uninformative edge cells shown as results, an unhelpful exposure<=0 refusal, and `slogdet` warnings with a larger basis. Maintainer direction: no D3; stabilise, then re-wire and deprecate the older model. Active plan: `PLAN_gam_dashboard_stabilise_retire.md` (S1-S3, R1-R3). **Answered 2026-11-08 (maintainer, PR #282): ADR-264 and the plan confirmed; order S1, then R1 in parallel, then S2/S3; saturation threshold 0.95.** **Still open:** ADR-263 is "IMPLEMENTED, awaiting confirmation" - say "ACCEPTED" to flip it.

## 2026-11-09 - S1 IMPLEMENTED (ADR-265, PROPOSED; harness/MEASUREMENT, not parity)
`polaris_re/gam/fit_report.py` (saturation flag, surface mask, exposure helpers), `GamSummary` prints a "Basis saturation" line, the page shows an edf/coefficients table + warning per saturated term, masks the MI surface (count stated, CSV blank + `mask_reason`), and refuses non-positive exposure by cause with a "Drop these rows" option (default off). Constants fixed in ADR-265 before the first run: saturation 0.95, mask multiple 5 x the median band. Tests: `tests/test_gam/test_fit_report.py`, `tests/test_dashboard/test_gam_fit_section.py`. Session log: `DEV_SESSION_LOG_2026-11-09_gam_dashboard_s1.md`.
**Next:** S2 and S3 are released once S1 merges; R1 (docs only) may run in parallel.
**Maintainer questions (S1).** (i) Confirm ADR-265 (PROPOSED -> ACCEPTED), in particular the mask multiple 5 (chosen from your 2026-11-08 descriptive band numbers; the first real-data look is yours: tell me how many cells it masks on a `mid` cell and whether that matches your eye). *Recommended:* accept; if the masked share looks wrong, that is a result to report, not a reason to retune in this slice. (ii) Non-positive `q_base` also makes the `log_expected` offset non-finite; S1 only handles exposure as the plan says. *Recommended:* fold a `q_base` check into S3 or leave it. (iii) ADR-263 is still awaiting an explicit "ACCEPTED".

### 2026-11-09 - S1 tier-L readings (PR #283; maintainer's cowork run, MEASUREMENT, own criterion, one machine; relayed text, not re-verified)
Files: aggregated ILEC `ilec_cells_agg` (965 rows) and `ilec_cells_agg_b` (5,659 rows; 86 with exposure <= 0 -> 5,573 fitted). Surface grid 121 ages x 7 years = 847 cells in every run.

| run | rows fitted | k (age/year) | s(age) edf/coef | s(year) edf/coef | ti edf/coef | REML | mask (of 847) | median band |
|---|---:|---|---|---|---|---:|---|---:|
| 1 | 965 | 8/5 | ~100%, flagged | ~97%, flagged | not read | not read | 14 (6 no exposure, 8 wide) | 0.013 |
| 2 | 965 | 20/7 | 99%, flagged | 98%, flagged | not read | 1321 | 11 (6, 5) | 0.0139 |
| 3 | 5,573 | 8/5 | 6.9986/7, flagged | 3.8992/4, flagged | 10.32/16 (65%) | 197,877 | 14 (6, 8) | 0.0128 |
| 4 | 5,573 | 20/7 | 18.85/19, flagged | 5.89/6, flagged | 10.42/16 (65%) | 196,316 | 11 (6, 5) | 0.0139 |

Confirmed: the saturation flag fires on both main smooths in all four runs, including at k=20/7 (the basis is still the binding constraint; `ti` is not saturated); the exposure gate flow (red error naming "86 of 5659 rows", no Run button, tick -> "Dropped 86 row(s) ... 5573 remain" -> Run button) works; the masked cells render blank.
**Open, not answered by the run:** (i) the requested eye test (are ages 0-20 and 120 blanked, 30-90 kept?) was not reported. (ii) Only 11-14 of 847 cells are masked (1.3-1.7%), yet the 2026-11-08 readings had bands of 0.4-1.2 at ages 0-20 and 120 (about 20+ ages x 7 years). Either those edges are not wide relative to 5 x the median here, or the earlier bands were on another model/scale. Per plan §5.6 this is a result, not a reason to retune 5; it needs the edge-band widths (youngest/oldest age, one year) read from the CSV. (iii) Runs 1 and 3 give the same 6 + 8 split on different files, and runs 2 and 4 the same 6 + 5: plausible if the masks are driven by the same grid edges, but worth confirming it is not a stale-display artefact. (iv) Runs 1-2 edf/REML were partly quoted from earlier sessions, not read in this run.

### 2026-11-09 - S1 edge-band reading from the Run 1 CSV (maintainer's cowork, tier L, MEASUREMENT; relayed text)
Run 1 (965-row file, default k=8/5), year 2016: band `mi_upper - mi_lower` is 0.0430 at age 0, 0.0415 at 1, 0.0399 at 2, ... 0.0243 at 118, 0.0253 at 119, 0.0264 at 120; median 0.01275, so the 5x cutoff is 0.0638. Edge ages at mid-years sit at about 2-4x the median (age 115-120 peaks at 4.1x in 2013), under the cutoff. The 8 wide-band cells are ages 0-5 in the first and last calendar years (2013, 2019); the 6 no-exposure cells are ages 118-120 in 2017-2018 (reported as seen in both files). Same corners drive the identical 6+8 / 6+5 splits across files, per the reporter.
**Reading:** the mask behaves as specified on these files; the 5x multiple was not tuned and the result does not call for it. **Unverified:** the reporter's explanation that the 2026-11-08 bands of 0.4-1.2 came from "a different model (likely the full frame with the larger bam surface)" is a guess, not a measurement; those numbers stay unreconciled with these ones. S1 is ready for the maintainer's ACCEPTED on ADR-265 (the 5 is now checked on two aggregated files; it has not been checked on row-level cells).

**2026-11-09: the maintainer confirmed ADR-263 and ADR-265 as ACCEPTED** (working conversation). S1 awaits merge; S2/S3 release on merge; R1 may start.

## 2026-11-09 - S2 DONE as a finding (ADR-266, ACCEPTED; MEASUREMENT, no mgcv, no parity)
48 synthetic fits of the D2 default formula (`gam` and `bam`; k 8/5 and 20/7; aggregated and row-level grain; plus ages 0-120 with fading exposure) produced **zero warnings**; every `gam` fit converged with all `slogdet` calls finite and `sign +1` (max condition number 6.4e8); `bam` makes no `slogdet` call. The warnings the maintainer sees on real cells are therefore NOT reproduced and the mechanism class is not named. The page keeps R-04 unchanged. Script: `scripts/gam_slogdet_warning_study.py` (`wide` argument for the second set). Session log: `DEV_SESSION_LOG_2026-11-09_gam_dashboard_s2.md`.
**Maintainer questions (S2).** (i) Run `uv run python scripts/gam_slogdet_locate.py DATA.csv "<formula>" gam` on one cell that logs the warnings and paste the output (derived scalars only). *Recommended:* one aggregated `mid` cell at k=20/7 and, if available, one row-level cell; that output names the mechanism or shows the warning is not from `reml_score_general`. (ii) `bam` raised "X'WX + S_lambda is not positive definite" on 5 of 24 synthetic `bam` fits (data dependent). *Recommended:* fold into S3 (it wires `bam` for `amount`): check the page shows that message and decide whether it is a limitation to record; I did not register a slice (plan forbids splitting without your comment).
**Next:** S3 (released). R1 (docs only) may run in parallel.

**S2 maintainer answers (PR #285 review, 2026-11-09; relayed text, tier L, MEASUREMENT).** ADR-266 ACCEPTED. Four converged real-data fits on the aggregated ILEC files (965 rows k=8/5: edf ~22, REML 2882; 965 rows k=20/7: ~36, 1321; 5,573 rows k=8/5: 22.22, 197,877; 5,573 rows k=20/7: 36.16, 196,316) showed the R-04 caption only; the maintainer reads the warnings as benign near-singular-penalty artefacts and says no locator run is needed (`scripts/gam_slogdet_locate.py` stays as a diagnostic). That mechanism is the maintainer's reading, not measured here. Q2 answered: **yes, fold the `bam` non-PD refusal into S3.** The review also notes `main` already carries the R-04 handling.

## 2026-11-10 - S3 IMPLEMENTED (ADR-267, PROPOSED; harness/MEASUREMENT, closed-form truth, not parity)
Built: `render_gam_section(cells, basis)` (amount basis: `death_amount`, `log_amount_exposed`/`log_expected_amount`, quasipoisson start, exposure gate and mask on `amount_exposed`), `failure_hint` for the `bam` non-PD refusal, `tests/test_gam/test_improvement_truth_sharp.py`, `scripts/gam_s3_truth_report.py`. **Results (a miss is a result):** (1) the pre-registered property "an unflagged miss is a failure" FAILS: 6 of 26 fits (z up to 5.17, coverage 0.645-0.925); (2) mechanism: the step lives in `ti(age, year)` (edf 3.9 of 16, 24%), whose margins default to 5 and ignore the `s()` `k`; the 0.95 flag stays silent because a too-small basis shows LOW edf; (3) post-hoc, not pre-registered: `ti(k=c(12,7))` gives 0 of 20 unflagged misses, max z 2.96; (4) amount-basis scale-invariance bound 1e-6 missed at 6.55e-5 (mgcv tier 1 also not exactly invariant, hypothesis only). The two failing gated tests are `xfail(strict=True)` with the reason; bounds are not widened.
**Maintainer questions (S3).** (i) The saturation flag is necessary-not-sufficient. *Recommended:* leave the 0.95 rule as is, and ask for a plan decision on either a basis-adequacy diagnostic (mgcv's `k-index` idea; a new construct, so it needs your go) or simply a larger default `ti` margin. (ii) Raise the page's default `ti` to `k=c(12,7)`? It removed every miss on the ten sharp-truth seeds but is post-hoc and slower; the smooth-truth D2 suite should be re-run first. *Recommended:* yes, as its own small change after the D2 suite is re-run with it (needs your go; I did not change the default). (iii) Amount basis: quasipoisson is the starting family; confirm that is what you want (a count-like Poisson on dollars would treat dollar deaths as exact counts: edf 12.0 vs 3.8 on the same draw). (iv) Real-data check: run the amount basis on one aggregated ILEC `amount_exposed`/`death_amount` cell and report the band widths. **Next:** R1 (docs only).

**S3 maintainer answers (2026-11-10, PR #286 conversation).** (1) k-check: YES, registered as S4. (2) Dispersion: option C first, registered as S5 (report-only). (3) Core variables: age, duration, sex, smoker + calendar year and face band, not more granular. (4) Default `ti` margins: NOT changed now; the real fix is custom knot placement plus duplicated age/duration columns so `ti` knots differ from the `s()` knots (FUTURE in the plan). Cowork ILEC run sheet: written when S4/S5 are merged, so one run covers the amount basis, `ti` margins and both diagnostics; derived scalars only. Next session: R1 (docs only), per the plan order.

## 2026-12-28 - R1 DONE (ADR-272, ACCEPTED; docs only)
Read at `6e6660b`. A row is one place outside the models that builds one or uses something from `experience_gam.py`, plus the parts nothing calls. `PenalizedTensorMIModel` and its conformance files are left out: ADR-271 has since deleted them (PR #290), and no row or line number below changed. The maintainer accepted every row and all five recommendations of ADR-272 on 2026-12-28 ("Accept all five").

**Counts: 6 migrate, 4 keep, 5 retire.** "Pricing-adjacent" means it writes a scale that `experience save` can store and `price --improvement-version` can then use. No row runs a fit inside a priced run.

| row | caller | uses | decision | pricing-adjacent | pinned by |
|---|---|---|---|---|---|
| C1 | `polaris experience improvement` (`cli.py:4259`) | `TensorMIModel` | migrate | **yes** | `test_cli_experience.py` (flat MI recovered to 1e-9, long grid, ultimate rate) |
| C2 | the same with `--bayesian`, `--project-horizon` (`cli.py:4244`) | `BayesianTensorMIModel` | migrate | **yes** | `test_cli_experience.py` (surface, projected grid), `test_experience_mi_custom_scale.py` |
| C3 | `polaris experience fit` (`cli.py:4459`) | `ExperienceGAM` | migrate | no | `test_cli_experience.py` (factor ratio to 1e-3, effects CSV columns, amount basis) |
| C4 | dashboard projection fan (`experience_improvement.py:425`) | `BayesianTensorMIModel` | migrate, with C2 | no | `test_dashboard_flows.py::test_bayesian_projection_path` |
| C5 | recovery deck (`experience_validation.py:186`), run by `polaris benchmark` (packs `experience` and `full`, the default) and notebook 05 | `TensorMIModel` | migrate, with C1 | no | `test_experience_improvement_pack.py`, `test_statutory_deck_pack.py`, `test_cli_benchmark.py`, notebook 05's test |
| C6 | diligence harness (`experience_diligence.py:1670`), run by `scripts/experience_diligence.py` | `TensorMIModel` | migrate, last | no | `test_experience_diligence.py` (78 tests); committed HMD and ILEC reports, read by notebook 06 |
| C7 | base-rate step of the CLI (`cli.py:3998`) | `attach_base_rate` | keep | input to C1-C3 | `test_cli_experience.py` (table path) |
| C8 | loaders (`experience_loaders.py:42`) | column constants | keep | no | `test_experience_loaders.py` |
| C9 | plots (`viz/experience_plots.py:36`) | `MISurface`, `MIProjection` | keep | no | `test_experience_plots.py` |
| C10 | ILEC trial (`scripts/gam_ilec_trial.py:41`) | `COUNT_MEASURES` | keep | no | `test_ilec_trial.py` |
| C11 | dashboard legacy effects panel (`experience_improvement.py:176`) | `ExperienceGAM` | retire | no | `test_dashboard_flows.py` |
| C12 | dashboard legacy surface, band width, CSV (`experience_improvement.py:177`) | `TensorMIModel` | retire | no | `test_dashboard_flows.py` |
| C13 | `rpy2` oracle (`experience_oracle.py:186`) | `TensorMIModel`, `fitted_glm_arrays` | retire | no | `test_experience_oracle.py` |
| C14 | none: exported from `analytics`, only its own tests use it | `HierarchicalMIModel` | retire | no | `test_experience_mi_hierarchical.py` |
| C15 | none: only its own tests use it | `GAMFitResult.export_to_mortality_csv` | retire | no (would write a mortality table) | `test_experience_gam.py` |

**Not callers.** `assumptions/improvement.py` and `gam/effects.py` name the older classes in docstrings only. Notebook 06 reads the committed JSON and fits nothing. `test_experience_gam_ramp_diagnostic.py` is a record of how `TensorMIModel` behaves (`MEASUREMENT_gam_ramp_mechanism.md`); it lives as long as the model, and so does `test_experience_mi_band_coverage.py` (ADR-271). The REST API and the MCP server reach no older model.

**The pricing hand-off, and what pins it.** Fit (C1, C2) -> CUSTOM scale JSON -> `experience save` -> version store -> `load_improvement_version` in `pipeline.py` and `services/pricing.py`. Everything from the JSON on is independent of the fitter and stays: `test_experience_mi_custom_scale.py`, `test_cli_experience_versions.py`, `test_cli_config_improvement.py`, `test_pricing_improvement_version.py` and `TestVersionedImprovementSelector`. The five goldens select no version, so they check that nothing changes without one; they do not cover a fitted scale.

**What `hgam` covers, by model** (0.5.0, read from its source and the adapter, not run):

| older model | in `hgam` | not the same, or missing |
|---|---|---|
| `TensorMIModel` | `s(age) + s(year) + ti(age, year) + s(duration) + factors + offset(log_expected)`, poisson or quasipoisson; surface and band from `gam/effects.py`, whose `step=` also gives C6's multi-year windows | penalised, not fixed-df, so `--age-df`, `--year-df` and the `*_degree` flags have no direct equivalent (`k` is an upper limit); no static-base guard |
| `ExperienceGAM` | the same without `year` | `partial_effects` are centred, while `all_effects` gives the A/E multiplier at reference values with the overall level included. The CLI's CSV can keep its meaning through `predict(se_fit=True)` at those values |
| `BayesianTensorMIModel` | the same fit; `Vp` is a posterior covariance and `unconditional=True` adds smoothing-parameter uncertainty | smoothness is estimated, where the older model fixes its length scales; no projection function (ADR-272, finding 3) |
| `HierarchicalMIModel` | `s(segment, bs="re") + s(segment, by=year, bs="re")` | variances by REML, not EM; no sum-to-zero constraint; no credibility table |

**C5 may miss its tolerance.** The deck asks for 1e-6 on a noiseless truth. The flat case is a straight line in year, which the penalties leave alone. The age-declining case is not exactly a straight line in age on the log scale: at the penalties' straight-line limit the improvement rate would be off by about 1e-5 at the deck's ages (arithmetic, not a fit). R2-b measures it. If it misses, change the deck's truth to one the model holds exactly; do not widen the tolerance to fit the result.

**Next (as of 2026-12-28; the go came on 2026-12-29, below):** the maintainer's written go for R2; the first step is R2-a in ADR-272. S4 and S5 are registered and not started. S4 bears on C1: it is the check that would flag the sharp-truth misses of ADR-267, which the saturation flag does not see.

## 2026-12-29 - R2 released; R2-a IMPLEMENTED (ADR-272 amendment 1)
The maintainer gave the written go for R2-a to R2-f ("Yes", quoted with its question in the amendment). R3 got its own on 2026-12-30 (ADR-280).

| slice | what | status |
|---|---|---|
| R2-a | C7-C10 to `analytics/experience_contract.py`, no behaviour change | merged 2026-12-29 (PR #293) |
| R2-b | `hgam` improvement model beside `TensorMIModel` on synthetic data; decides the default `k` | merged 2026-12-29 (PR #294, ADR-273 ACCEPTED) |
| R2-c | C3 `experience fit` | merged 2026-12-29 (PR #295, ADR-274 ACCEPTED) |
| R2-d | C1 and C5 | merged 2026-12-30 (PR #296, ADR-275 and its amendment 1 ACCEPTED) |
| R2-e | C2, C4; C11 and C12 go | merged 2026-12-30 (PR #297, ADR-276 ACCEPTED) |
| R2-f | C6 | merged 2026-12-30 (PR #298, ADR-277 and ADR-278 ACCEPTED: `fit_improvement` gets a random effect for the year). ADR-279 (ACCEPTED) then lets that effect change in a straight line with age; merged 2026-12-30 (PR #299) |
| R3 | `DeprecationWarning` on the four older models and on C13 and C15; C11 and C12 went with R2-e | merged 2026-12-31 (PR #300, ADR-280 ACCEPTED) |

**R2-b, result (ADR-273).** `fit_improvement` in `analytics/experience_hgam.py` returns an `MISurface`; R2-d is its first caller. On 160 made-up draws with bounds fixed beforehand it is 3.1 to 6.8 times more accurate than `TensorMIModel`. The dashboard's sizes (8 / 5 / `ti` 5, 5) miss the coverage bound in 3 of 8 cases, and 20 / 7 / (12, 7) in none.

**Maintainer question (R2-b), ANSWERED 2026-12-29:** which sizes should `fit_improvement` use by default? "The larger k", that is 20 / 7 / (12, 7).

**Found on the way (on `main`, not new; fixed for `experience fit` by R2-c).** The older models choose a factor's reference level as the most common one and break ties in an order that `polars` does not fix. With tied cell counts `ExperienceGAM.all_effects`, and so `polaris experience fit`, gives a different level from run to run: 0.935 to 0.952 for one age effect on made-up data. The replacement needs a fixed rule. Improvement surfaces are not affected beyond rounding, because the reference cancels.

**R2-d, the deck (ADR-275).** The recovery deck's age-declining truth is now straight on the log scale; its tolerance stays.

## 2026-12-31 - R3 IMPLEMENTED (ADR-280, ACCEPTED)
The older models warn and name their replacement; nothing is removed and no number changes. ADR-280 lists what still uses each one. This is the last of R1 to R3; S4 and S5 are registered and not started. The maintainer accepted ADR-280 on 2026-12-31 UTC ("Accept ADR-280"). Whether and when to remove the models is a separate decision, with no date set. ADR-280 names the two things to settle first: the committed HMD and ILEC reports, which only `TensorMIModel` can repeat, and `--bayesian`, the one fit that needs no optional extra.

## 2026-12-31 - year effects in the page's default formula (ADR-281, ACCEPTED; PR #301)
R3 merged (PR #300). The maintainer then released this ("Start the dashboard fix"). The default formula gets `fit_improvement`'s two year effects, on counts and amounts, and stays editable. Measured through the page's own functions with bounds committed before the run: error 0.66 times today's, no cell of 432 worse. On 5 and 6 years the band still holds the truth only 72% to 74% of the time. No existing test changes. The maintainer accepted ADR-281 the same day ("Accept ADR-281").

## 2027-01-01 - a warning on few years (ADR-281 amendment 1; PR #303)
The maintainer asked for it ("Do the band warning"). On 8 calendar years or fewer the page says that its band can be too narrow, and how often it held the truth. The limit is measured: with many deaths and yearly effects of 1% the band of the last year holds the truth 64% to 79% of the time on 3 to 8 years, 84% on 9 and 94% on 15. No fit or number changes. The same PR records ADR-268 and ADR-270 as ACCEPTED ("accept the 2 ADRs"), and ADR-270's amendments 1 and 2 as ACCEPTED ("I accept amendments"). ADR-270's "Not decided here" point stays open. ADR-267 is still PROPOSED.
