# Plan: a Python GAM engine at parity with `mgcv` for the mortality-improvement workflow

> **2026-12-26 (ADR-269): the engine this file is about is no longer in this repository.** It moved to
> [`hgam`](https://github.com/jonathancrawford05/hgam), and its modules, scripts and `mgcv` comparisons
> here were deleted (last on main at `e0167e5`). Work on it continues there, not from this plan.

**Source:** maintainer direction 2026-08-10 (the target model form, supplied as R).
**Predecessors:** ADR-189 + amendment 1 (the conformance suite, and the first run that
used it), ADR-185 through ADR-188 (the penalized fitter this epic reuses).
**Supersedes:** `PLAN_penalized_mi_surface.md` slices 6-7 — see §8.
**Total slices:** **7** autonomous, plus one deferred to a later epic. **Plus slice 1b**
(inserted 2026-08-16, PR #197 review): mgcv-native per-term extraction, split out of
slice 1 rather than left folded into slice 2 — see
`docs/WORK_ORDER_slice_1b_mgcv_native_extraction.md`. **Plus slice 5b** (the production
path, `PolarisGAM` from a `ModelSpec`; inserted 2026-08-25, DONE same day, ADR-208),
**slice 5c** (`log|S|₊` under badly scaled λ plus the observed-Hessian weight, Wood
2011 §3.1/Appendix B and eq. 4; inserted 2026-08-25, DONE 2026-08-29, ADR-210 — both
defects closed to float precision at fixed `sp`, tier 1 and tier 3 identical), and
**slice 5d** (inserted 2026-08-29 after 5c's own measurement re-diagnosed the
free-`sp` residual as an optimiser-convergence question rather than a criterion one;
DONE the same day, ADR-212 — a finite-difference-step defect confirmed and fixed at
both tiers, and the remaining `log10(sp)` residual localised to weak identifiability
on one block rather than a defect, unblocking slice 6), **slice 5e** (inserted
2026-08-29/30, DONE 2026-08-30, ADR-213 — best-of-N multi-start built and measured;
recovers a real N=4 convergence failure, single-start already sufficient on a
covariate-DECOUPLED N=8 stress case), and **slice 5f** (inserted 2026-08-30, DONE
2026-08-31, ADR-214 — the same question on a covariate-SHARING N=8 structure;
single-start sufficient there too, and MORE stable than either of slice 5e's own
readings), and **slice 6b** (inserted 2026-08-31, ADR-215 — slice 6's own Stage A
closed the same day; a multi-term fit including an `sz` term, ADR-206's own
Stage-B pattern, remains open and is registered rather than left implicit). The
letter suffixes exist so inserting work does not renumber slices 6 and 7 and
break every cross-reference to them.
**Estimated scope:** the largest numerical undertaking in the project. Sized honestly
below rather than optimistically.

---

## 1. The target, stated as the maintainer stated it

This is the *selected* model form from the maintainer's own exploration, and it is the
north star. Everything in this plan exists to fit this and report from it.

```r
my_knots <- list(PolYear = c(1, 2, 3, 5, 10, 21),
                 AttdAge = c(1, 2, 4, 7, 14, 18, 24, 35, 50, 70, 85, 90, 95))

hgam_formula <- (DthCnt / ExposCnt) ~
  FaceSize + Smoke + FaceSize:Smoke +                                  # parametric
  s(AttdAge, k = 13, bs = "cr") +                                      # reference age
  s(PolYear, k = 6,  bs = "cr") +                                      # reference duration
  ti(AttdAge, PolYear, k = c(13, 6), bs = "cr") +                      # age x duration
  s(FaceSize, AttdAge, bs = "sz", k = 13, xt = list(bs = "cr")) +      # level deviations
  s(Smoke,    AttdAge, bs = "sz", k = 13, xt = list(bs = "cr")) +
  s(FaceSize, PolYear, bs = "sz", k = 6,  xt = list(bs = "cr")) +
  s(Smoke,    PolYear, bs = "sz", k = 6,  xt = list(bs = "cr")) +
  s(AttdAge, by = StudyYear_C, k = 13, bs = "cr")                      # the MI term

bam(hgam_formula, family = binomial(link = "cloglog"), weights = ExposCnt,
    knots = my_knots, discrete = TRUE, select = TRUE, nthreads = ...)
```

**Measured on synthetic data of this shape** (R 4.6.1 / mgcv 1.9.4 locally 1.9-1;
30,000 rows; `FaceSize` and `Smoke` both two-level):

| | `select = FALSE` | `select = TRUE` |
|---|---:|---:|
| coefficients | 110 | 110 |
| smooth terms | 8 | 8 |
| **smoothing parameters** | **13** | **21** |
| total edf | 47.36 | **16.96** |
| fit time (30k rows) | 0.57 s | 0.76 s |

Basis classes required: `cr.smooth`, `tensor.smooth` (`ti`), `sz.interaction`, and a
`cr` basis scaled by a numeric `by` variable.

**A secondary target** — the same maintainer's earlier `bam` form with `bs="fs"`
factor-smooths and a Poisson/log-offset response — is *not* in this epic's scope. `sz`
supersedes `fs` in the selected form. It is recorded in §7 so a later epic can pick it up.

### What this fixes, narrowly

The existing engine fits a **two-margin P-spline tensor with difference penalties** and
selects two smoothing parameters on a grid. The target needs eight terms, three basis
classes it does not have, 13-21 smoothing parameters, a binomial/cloglog response with
prior weights, and user-supplied non-uniform knots. **The fitting core carries over; the
basis layer is a rebuild.** That is the honest description and it is why this is a new
epic rather than slices 8-12 of the old one.

### What it explicitly does not fix

**It does not replace `mgcv` in the maintainer's workflow.** The purpose is a Python
engine that can *stand in* for `mgcv` on this workflow, verified against it. `mgcv`
remains the oracle, and remains the tool the maintainer explores in.

**It does not implement `gamboost`.** Componentwise boosting is a different algorithm
with different regularisation (early stopping and step length, not smoothing parameters)
and **no likelihood covariance at all**. The maintainer uses it for feature selection;
`select = TRUE` provides shrinkage-based term selection inside penalized likelihood,
which is why the parity target can be `mgcv`-only. `mboost` is in the oracle image
(digest below) for exploratory comparison, not as a parity target.

## 2. Design anchors

Numbered so slices can cite them, in the style this project has used four epics running.

**Anchor 1 — two-stage conformance: construction before fit.** Every term is verified in
two separable stages, and Stage A comes first.

| stage | question | mechanism | tolerance |
|---|---|---|---|
| **A — construction** | does our `X` block and each `S_j` equal `mgcv`'s? | extract both, compare matrix-wise | tight (§3 slice 1) |
| **B — fit** | given a shared `(X, {S_j})`, do we get the same answer? | the existing `paraPen` route | already 5e-13 (ADR-189 amd 1) |

**This is the anchor the whole epic rests on**, because a basis defect and a fitter defect
are different defects and a single end-to-end comparison cannot tell them apart. Measured
and proven feasible before this plan was written: `predict(type="lpmatrix")` reproduces
`predict(type="link")` to **3.553e-15**, and all penalty blocks are extractable per term
with coefficient index ranges and ranks.

**Anchor 2 — the fitted surface is the acceptance criterion; coefficients are not.**
`mgcv` reparameterises smooths internally and absorbs identifiability constraints, so `β`
is basis-dependent while `η` is not. Two correct implementations can agree exactly on the
surface and share not one coefficient. Therefore:

1. **Primary metric — the MI contrast.** `η(age, year+1) − η(age, year)` on a pinned
   prediction grid. Basis-invariant, and it is the number that reaches a reader.
2. **Secondary — `η` itself** on the same grid, on the link scale.
3. **Localising — per-term contributions** (`predict(type="terms")`), which say *which*
   term drifted.
4. **Uncertainty — `√(cᵀVc)`** on the same contrast rows. Also basis-invariant.
5. **Coefficients are compared in Stage A only**, where the basis is the thing under test.

Tolerances are stated **on the link scale and on the response scale separately**, because
1e-6 in `η` means something different at `q = 0.001` than at `q = 0.5`.

**Anchor 3 — a term specification is data, not code.** The engine takes a list of term
objects (basis, `k`, knots, `by` variable, factor, penalty order) plus a family / link /
weights / offset spec. The maintainer needs to move between configurations; if a
configuration is a code change, that workflow does not exist. New conformance cases are
then **fixtures**, not new modules.

**Anchor 4 — `k` and knots are inputs, never tuned.** The target's knots are hand-chosen
and markedly non-uniform (`AttdAge` from 1 to 95 in thirteen unequal steps). The engine
accepts supplied knots and **never derives its own when they are supplied**. When they are
not, it reproduces `mgcv`'s default placement — which is itself a Stage-A comparison, not
a guess. `k` is checked against `edf` as an upper bound, carried from the old epic's
Anchor 5.

**Anchor 5 — weights and offsets are orthogonal controls, and both are supported.**

| idiom | response | weights | offset | `η` estimates |
|---|---|---|---|---|
| **absolute** (the target) | `deaths / exposure` | exposure | none | log force of mortality |
| **relative / A-over-E** | same | exposure | `log(−log(1 − q_base))` | log of the A/E force ratio |

The offset is what makes a model *relative*; the weights are how the likelihood learns
how much each cell counts. **A/E is what `η` estimates, not an input** — putting A/E in as
an offset *and* modelling it would double-count, and the plan says so here so nobody tries.

**Anchor 6 — the oracle runs locally, in seconds.** `apt-get install r-base-core
r-cran-mgcv r-cran-jsonlite` takes ~3.5 min once; the ten-cell suite runs in 2.2 s and
`bam(discrete=TRUE)` at 125,000 rows in 1.69 s. **This retires ADR-189's governing
premise.** "The expensive resource is the round trip" was true when no environment had R;
it is false now. Iterate locally, confirm on the pinned digest, and stop designing around
a cost that no longer exists.

**Anchor 7 — the existing engine stays until a new one demonstrably matches it.**
**AMENDED 2026-08-24 (maintainer-authorized, ADR-207).** `TensorMIModel` and
`PenalizedTensorMIModel` are not deleted, and no caller is silently re-pointed at a
different implementation. **Building a new production path from the tier-3-verified
parity components is explicitly permitted and is this epic's intended route.** A caller
moves to it only when the new path has been measured against the old one on the same
input and the comparison is committed. The QA goldens and the λ=0 oracle chain keep the
old engine alive regardless.

> **Original form, and why it changed.** It read: *"the existing engine stays.
> `TensorMIModel` and `PenalizedTensorMIModel` are not deleted or silently re-pointed.
> Every committed report was produced by them, the QA goldens depend on nothing moving,
> and the λ=0 oracle chain needs them alive."* Carried verbatim from the old epic's
> Anchor 6, where it held for five slices, and it held for six more here.
>
> One of its three reasons is discharged: ADR-204's provenance stamps now give committed
> reports their own drift detection, so the old engine is no longer their only warrant.
> The other two — the QA goldens and the λ=0 oracle chain — are untouched and keep the
> engine alive.
>
> **What the anchor cost, which is why it moved.** By protecting the shipped engine it
> left every verified component homeless: nine tier-3-verified modules and nothing
> permitted to compose them, so each had to justify itself as a conformance artifact.
> Three ADRs (199, 200, 205) each stopped at Stage A or N=2 naming the same missing
> assembler — named three times, built zero, because nobody schedules scaffolding. The
> assembler and the production engine are the same object; the anchor was the reason
> that could not be said. See `docs/WORK_ORDER_multi_term_assembly.md`.
>
> **What did NOT change:** nothing is swapped silently, and the old engine stays. The
> long-open "re-point `smoothing_uncertainty` at `gam_uncertainty`" item is **withdrawn**
> rather than granted — ADR-207 decision 3.

**Anchor 8 — never tune a tolerance or a constant to close a gap; derive it.** This
project has earned this twice: ADR-188 refused to widen its way past a failing coverage
gate, and the maintainer restated the rule on PR #192. A tolerance chosen because it makes
a check green measures nothing.

**Anchor 9 — anything adopted from `mgcv` is marked adopted until `mgcv` has been run.**
Carried from the old epic's Anchor 8, where the clause about refutation was not decoration:
it fired, and the refutation (the Kass-Steffey covariance under-inflates) is the most
valuable result that epic produced. **`gamma`'s status update, 2026-08-21:** run and
AGREES (level 5, ADR-197/198) — moved from "adopted, unmeasured" to "adopted, measured,
AGREES". Its tolerances (0.5, 1.0) stay PROVISIONAL for now (ADR-198, the routine's own
reading — not a maintainer ruling): one passing exchange derives nothing, and Anchor 8
forbids tightening a bound *because a check went green*. This is not a gate on a later
session: once more conformance cells give something to derive a tighter number from,
tightening them is ordinary parity work — do it, and record the derivation that justifies
the new value.

## 3. Slices

Ordered so that slices 1-3 are verifiable **without** the outer optimiser, which is the
largest single piece of work and sits at 4.

### Slice 1: the Stage-A harness, and a term spec to hang it on

- **Status:** DONE (raw path only) (2026-08-15b) — see
  `docs/CONTINUATION_mgcv_parity_engine.md` for what shipped. The mgcv-native half is
  slice 1b (below), not slice 2 — `docs/WORK_ORDER_slice_1b_mgcv_native_extraction.md`
  is its authoritative spec.
- **Depends on:** nothing (the conformance harness from ADR-189 is on `main`)

**Scope.** An R-side extractor that emits, per term: the design block, every `S_j`, the
coefficient index range, the rank, the knots actually used, and the label. A Python
comparator for the same. The term-spec dataclasses of Anchor 3.

**Prove the harness on a known-good basis first.** The existing B-spline/difference-penalty
basis is already verified to 5e-13 through the fitter. Run Stage A on *that* before any new
basis exists, so a Stage-A disagreement later is attributable to the new basis rather than
to the harness. A harness first exercised on the thing it is meant to judge cannot be
trusted.

**One risk to resolve inside this slice, not later.** `predict(type="lpmatrix")` returns
the design **after** `mgcv` absorbs identifiability constraints and reparameterises;
`smoothCon()` returns the smooth **before**. Which of the two Stage A compares against
changes what "our `X` equals `mgcv`'s `X`" even means. Decide it here, in writing, with
the measurement that justifies it.

**Acceptance.** ~~Stage A runs green on the existing basis.~~ **Corrected 2026-08-16, PR
#197 review:** that wording is what let a raw-only extractor read as satisfying the whole
slice — the "existing basis" is precisely the one with no `smoothCon` path. **The
extractor handles both a supplied basis and an mgcv-native basis, each cross-checked
against the fitted model.** The raw/supplied half shipped 2026-08-15b; the mgcv-native
half is slice 1b. The decision above is recorded (ADR-191). Nothing in `products/`,
`reinsurance/` or the CLI moves; `tests/qa/` untouched.

### Slice 1b: mgcv-native per-term extraction

- **Status:** DONE (2026-08-16). Tier 3 dispatched and returned (run 31946132947):
  the R script's `stop()`-gated internal guard passed on the pinned image — a
  genuine hard check, not a print — and the Python packaging raised no exception
  on the tier-3 payload. The per-metric diff table itself was not read (this
  environment's egress policy blocks the artifact blob-storage host); see
  `docs/CONFORMANCE_LEDGER.md` for exactly what was and was not confirmed.
- **Depends on:** Slice 1 (raw path — done)
- **Spec:** `docs/WORK_ORDER_slice_1b_mgcv_native_extraction.md`, in full, before writing
  code. Raised by the PR #197 review, which found the referent slice 1 needs already
  exists and is already tier-3-green (ADR-191, `scripts/smoothcon_lpmatrix_probe.R`) — so
  this is packaging (emit the existing per-term schema via `smoothCon()`, wire in
  `compare_term_extract`'s `knots` comparison) rather than new verification work, and
  Anchor 8 does not block it.

**Shipped:** `scripts/gam_term_extract.R`'s `smoothCon` branch (`extract_smooth_one`),
emitting the existing per-term schema for isolated `bs="cr"` cases (default knots
`k=8`/`k=13`, supplied knots `k=8`) with its own internal consistency guard against
`predict(type="lpmatrix")`/`m$smooth[[j]]`, promoted from
`smoothcon_lpmatrix_probe.R`'s one-off diagnostic into a standing check. Python side:
`extract_smooth_terms` (`gam_stage_a.py`) packages the R payload into `TermExtract`
— no independent Python basis exists yet, so this is packaging, not re-verification
(ADR-192) — and `compare_term_extract` now compares `knots`. The index-range design
question (work order §4) is settled in writing as ADR-192: assigned by the harness
assembling a term into a model, not read off a fit — an isolated term's model *is*
that term, so `[0, width)`.

**Caught one real bug** (Anchor 1's harness-first discipline doing its job):
jsonlite's `auto_unbox` collapsed the single-penalty `rank` field to a bare scalar,
breaking the Python side's iteration. Fixed with `rank = I(sm$rank)`.
`docs/CONFORMANCE_LEDGER.md` carries both tier readings.

**Acceptance.** See the work order §5. Confirmed at tier 3, same discipline as ADR-191 and
slice 1's `raw` path. `docs/CONFORMANCE_LEDGER.md` carries both tier readings. The
index-range design question (work order §4) is settled in writing, ADR-191's form.
`tests/qa/` untouched; goldens byte-identical.

### Slice 2: `bs = "cr"`, with supplied and default knots

- **Status:** DONE, 2026-08-17. `src/polaris_re/analytics/gam_basis_cr.py` — Wood's
  natural-cubic-spline construction, `mgcv`'s own default knot placement, and its
  `colMeans`-QR identifiability constraint, every detail read out of `mgcv`'s R source
  rather than guessed (ADR-194). Agrees with `smoothCon(bs="cr", absorb.cons=TRUE)` to
  float round-trip precision (~1e-14) on 5 cases — the harness's original 3 plus the
  target formula's own `AttdAge` (k=13) and `PolYear` (k=6) knot vectors, so acceptance
  criterion #1 below is met against the literal target knots, not a stand-in.
  `design_X`/`penalty_S`/`rank` are `INDEPENDENT` (`CR_BASIS_CLAIM`, `gam_stage_a.py`)
  — the epic's first genuine Stage-A parity result; `knots` agreement is checked too
  but reported separately, since it is ECHO rather than INDEPENDENT in the 3
  supplied-knot cases (PR #201 review [P1]). See ADR-194 and `docs/CONFORMANCE_LEDGER.md`.
- **Depends on:** Slice 1b (done — the mgcv-native extraction Stage A needs to check
  this basis against)

Wood's cubic regression spline: knots at supplied locations or `mgcv`'s default placement,
penalty the exact integrated squared second derivative. Stage A exact, term in isolation.

**This is the epic's first Stage-A parity slice** (ADR-193). Slices 1 and 1b built the
harness and are honest about being harness: slice 1's `X`/`S` are `ECHO` (Python supplies
them to `mgcv`), slice 1b's columns are all `TRANSPORT` (one producer, parsed by the
other). Neither compares a Python-computed basis against an mgcv-computed one, because
**no Python `cr` basis exists** — the shipped fitter builds a B-spline/P-spline tensor
(`experience_gam_penalized._basis`), which is a different construction entirely. Building
that basis is the substance of this slice; the harness is already in place to receive it.

**Parity claim (write this before the code, per `docs/VERIFICATION_STANDARD.md`):**

> `polaris_re`'s new `cr` basis computes `design_X` and `penalty_S` from the knot vector
> and Wood's basis/penalty definition; `mgcv` computes them via
> `smoothCon(s(x, bs="cr", k=…), absorb.cons=TRUE)`; compared on `design_X`, `penalty_S`
> and `rank`.

**Acceptance — every criterion names its provenance, so no harness result can tick one:**

1. **INDEPENDENT** comparison of `design_X`: Python's `cr` basis vs `smoothCon(...)$X`,
   `max_abs_design_diff < 1e-9`, for the target's own knot vectors *and* for `mgcv`'s
   default placement, at both `k = 13` and `k = 6`.
2. **INDEPENDENT** comparison of `penalty_S` to the same tolerance, over the same cases.
3. A disagreement is reported with which of the two (basis or penalty) drifted — and,
   because both are now independently produced, a disagreement is a *real result* about
   the basis rather than a broken round trip.
4. The Python producer takes **no R payload as an input** (the mechanical test). If the
   comparison needs the knot vector, it comes from the recipe — the same knots supplied
   to `mgcv` — not from `smoothCon()`'s output.
5. The slice's `VerificationClaim` declares `INDEPENDENT` for `design_X`/`penalty_S`, and
   `require_parity_evidence` gates the acceptance check.
6. Confirmed at tier 3 on the pinned oracle, per `docs/ROUTINE_MGCV_PARITY.md`.

**Carry forward from slice 1b:** `scripts/gam_term_extract.R`'s `extract_smooth_one` and
its four `stop()`-gated internal guards are a genuine independent producer *inside R*
(ADR-191) and are reused unchanged. What slice 2 replaces is the *left* operand —
`extract_smooth_terms`'s parse — with a real Python computation. `extract_smooth_terms`
itself remains useful for reading the reference payload, but it is the reference side,
not the Polaris side, once slice 2 lands.

### Slice 3: families, links and weights

- **Status:** DONE, 2026-08-17. `src/polaris_re/analytics/gam_family.py` (the
  `Family`/`Link` abstraction — standard GLM IRLS theory, Wood §3.1.2, no
  R-source archaeology needed) and `gam_fit.py` (`penalized_irls_general`, a
  general penalized-IRLS core proven to reduce to the already-verified Poisson
  recursion bit-for-bit, ADR-195 decision 1). `gam_family_conformance.py`'s
  `FAMILY_CLAIM` declares `eta`/`dispersion` `INDEPENDENT` and
  `require_parity_evidence` gates it — the epic's first Stage-B parity result
  outside the already-verified Poisson case. Confirmed at tier 3 (CI run
  32057694949): all four family/link/weight combinations agree to float
  round-trip precision (~1e-14 on `eta`) on the **first** measurement, no
  iteration needed. See ADR-195 and `docs/CONFORMANCE_LEDGER.md`.
- **Depends on:** Slice 1 (independent of 2)

Binomial with `cloglog` and `logit` on a proportion response with prior weights;
quasi-Poisson with `φ` estimated; Poisson with a log offset (already present). All four
confirmed to fit in `mgcv` on this term structure, so all four are verifiable.

**Acceptance.** At fixed `sp` on a shared design, `η` matches for each family/link/weight
combination — **met**, all four combinations, tier 3. `φ` matches where it is estimated
— **met** for quasi-Poisson (the one case `mgcv` estimates it), dispersion diff
9.671e-06 at tier 3. **Not yet run:** the absolute and relative idioms of Anchor 5 both
running end to end through this fitter (this slice built and verified the general IRLS
core itself, on a dedicated small shared design — wiring it through the absolute/relative
offset-vs-weight distinction on the target's own term structure is left to the slice that
assembles a full multi-term model, since no outer smoothing-parameter optimiser exists yet
for it to run against, slice 4).

### Slice 4: the outer optimisation — N-dimensional (f)REML

- **Depends on:** Slices 1-3
- **Status:** IN PROGRESS. **Part A DONE AND RESOLVED, 2026-08-18** (ADR-196): the
  REML score itself, generalized from `experience_gam_penalized.reml_score`
  (Poisson, exactly two hardcoded blocks) onto `gam_fit`'s general IRLS core
  (`gam_reml.reml_score_general`, known-scale families) — the criterion the
  outer search will need, built and measured BEFORE the search itself, since a
  search over a criterion known not to match `mgcv` would not be meaningful.
  **First measurement (tier 1 and tier 3 identical): the naive generalization's
  fit was correct (deviance matched `mgcv` to ~1e-11) but its multi-block REML
  score did NOT reproduce `mgcv`'s criterion shape** — an INDEPENDENT
  comparison that disagreed (a real result, ADR-193). **Resolved same day**:
  the maintainer supplied Wood (2011) directly; §2 eq. (4) names the missing
  term — the criterion needs the PENALIZED deviance `Dₚ = D(β̂) + β̂ᵀSβ̂`, not
  the plain deviance the first generalization used. Adding it closed the gap
  to float round-trip precision (~1e-12), tier 1 and tier 3 identical, CI run
  32142352655. `REML_SCORE_CLAIM`'s two quantities are both INDEPENDENT and
  both now agree — the epic's first Stage-C parity result.
  **`experience_gam_penalized.reml_score` (the shipped, production tensor-MI
  selector) had the identical omission — measured, then fixed. DONE
  2026-08-19/21** (ADR-197 and its resolution amendment): the work order
  `docs/WORK_ORDER_reml_penalized_deviance_production_check.md` measured it at
  both tiers, the maintainer gave the PLAN Anchor 7 sign-off for that one line,
  and `data/mgcv_exchange/synthetic/python_reference.json` was re-baselined
  through its own regeneration script. The two implementations now compute the
  identical criterion bit-for-bit. Conformance moved level 5 DISAGREES → AGREES,
  levels 1-3 AGREE throughout (no regression), level 4 unchanged and still
  DISAGREES (ADR-190's separate `dw/drho` gap). **Part B — the outer
  N-dimensional search itself — is now the epic's next piece of work**, with a
  registered prediction to test on arrival (ADR-198, in Acceptance below).
  **Part B's first slice DONE, 2026-08-22** (ADR-199, tier 1 and tier 3 both
  confirmed): `src/polaris_re/analytics/gam_reml_optimize.py`
  (`select_lambdas_continuous`) — a Newton/quasi-Newton search (SciPy
  L-BFGS-B) over `log10(lambda)` for any number of independently-scaled
  penalty blocks, built entirely on the already-verified
  `gam_fit.penalized_irls_general`/`gam_reml.reml_score_general`, no new
  fitting or scoring formula. **ADR-198's registered prediction HOLDS,
  decisively**: on the same four free-sp cells ADR-198 measured post-fix,
  `max_abs_log10_sp_diff` against `mgcv`'s own free-sp selection collapses
  from the grid's 0.0645/0.0791/0.1048/0.0776 to (tier 3) 6.9e-04/5.1e-05/
  1.7e-04/9.8e-04 — 2-3 orders of magnitude, landing at the search's own
  convergence tolerance rather than near 0.1, identical in verdict at tier 1
  and tier 3 (CI run 32544930172, oracle `sha256:0d54c192…` build 8).
  `CONTINUOUS_LAMBDA_CLAIM` (`gam_reml_optimize_conformance.py`) declares both
  compared quantities INDEPENDENT. Tested only at the existing 2-block designs
  (`d1`/`d2`/`d3`) — the module accepts any block count by construction, but
  nothing has exercised it above 2 yet; that is slice 5 onward's work once a multi-term
  mgcv-native model exists. `experience_gam_penalized.select_lambdas_reml`
  is untouched (PLAN Anchor 7) — see ADR-198 "Two searches, not one".

**This is the prerequisite for everything multi-term, and the largest piece of work in the
epic.** `select_lambdas_reml` sweeps a two-dimensional grid in ~200 fits. The target has
**13 smoothing parameters, or 21 with `select = TRUE`**; three points per dimension in 14
dimensions is 4.8 million fits. The grid is not slow here, it is impossible.

Newton (or quasi-Newton) on the (f)REML score in `log λ`, with the derivatives Wood gives.

**Acceptance.** At two smoothing parameters, it reproduces the existing grid's selection
to within the grid's own resolution — a regression check against something already trusted.
At 13, it converges on the target structure and lands within a stated distance of `mgcv`'s
`sp`, with `edf` agreeing **better** than `sp` does (see §6). Determinism across processes,
as ADR-186 required of the grid.

**Plus one registered prediction, added 2026-08-21 (ADR-198).** Part A's fix (ADR-196,
carried into production by ADR-197's resolution) left every free-`sp` conformance cell
disagreeing with `mgcv` by **less than half the grid's own refinement step** —
`max_abs_log10_sp_diff` of 0.0645 / 0.0791 / 0.1048 / 0.0776 against a half-step of 0.125,
where before the fix all four exceeded it (0.3145 / 0.1709 / 0.4322 / 0.6724). ADR-198
states the hypothesis that what
remains **is** the grid quantisation, and names part B as its decisive test:

> On `l2-free-sp`, `l2-free-sp-factors`, `l2-free-sp-kb` and `l5-gamma`, a continuous
> optimiser on the same criterion should drive `max_abs_log10_sp_diff` toward its own
> convergence tolerance rather than leaving it near 0.1.

**Measure this and record it either way** — a residual that stalls near 0.1 under a
continuous search refutes ADR-198 and means the criterion still differs from `mgcv`'s
somewhere, which is a more important result than the optimiser shipping. ADR-198 also names
a cheaper pre-test that needs no new code (re-run those cells at `refine_step = 0.05`);
running it first is optional but it is the fast way to learn the answer. Neither may be met
by moving a tolerance (Anchor 8).

**Out of scope here, explicitly:** replacing the *production* selector
(`experience_gam_penalized.select_lambdas_reml`) with a continuous search. It has two
dimensions where the grid is affordable, ADR-186 chose the grid deliberately to get
reproducibility by construction, and PLAN Anchor 7 protects it. If part B's optimiser
proves itself here, re-pointing production at it is a **separate** decision with its own
maintainer sign-off and its own answer to the determinism question — see ADR-198, "Two
searches, not one".

### Slice 5: `ti()` and the varying-coefficient MI term

- **Depends on:** Slices 2, 4
- **Status:** **DONE, 2026-08-24.** The MI term's own basis, `s(AttdAge, by = StudyYear_C)`,
  is **DONE (Stage A only), 2026-08-22** (ADR-200, tier 1 and tier 3 both confirmed,
  identical to the printed digit) — the epic's first INDEPENDENT Stage-A result for a
  numeric-`by` `cr` smooth. **`ti(AttdAge, PolYear)` is now also DONE (Stage A only),
  2026-08-24** (ADR-205, tier 1 and tier 3 both confirmed, CI run 32677470292) — the
  epic's second INDEPENDENT Stage-A result, and its first for a two-margin term.
  **The remaining Stage-B multi-term model is DONE, 2026-08-24** (ADR-206, tier 1 and
  tier 3 identical, CI run 32722872476): a three-term model (reference age smooth,
  the `by` term, `ti()`) fit together at fixed sp agrees with `mgcv`'s native fit on
  `eta` to 1.242e-10, first measurement — closing this slice's remaining scope. Not
  claimed: Anchor 2's primary MI-contrast-on-a-grid metric, or extending slice 4 part
  B's search to this design's N=4 blocks — both named as follow-on work in ADR-206.

`ti(AttdAge, PolYear)` — tensor interaction with the marginal main effects excluded. And
`s(AttdAge, by = StudyYear_C)` — a `cr` basis scaled by a numeric variable.

**The MI term is the cheap one and it is the important one.** 13 coefficients, and it says
log-hazard is linear in calendar year with an age-varying slope: the classic
mortality-improvement structure. The old epic's full `te(age, year)` tensor spent 38-60
coefficients on the same question and was the source of every conditioning problem from
ADR-184 to ADR-188. **Ship the MI term before `ti`** if they must be split — done, per
ADR-200: `mgcv` absorbs no identifiability constraint on a numeric-`by` smooth at all, so
the by-term's design is the *unconstrained* `cr` basis with each row scaled by the
by-variable, and its penalty is that same unconstrained `S`.

**`ti(AttdAge, PolYear)` reuses two per-margin `cr` constructions unchanged (ADR-194),
plus three steps derived by instrumenting `mgcv`'s tensor-smooth constructor directly
(ADR-205, Anchor 8): no reparameterization for `cr` margins (they set `noterp`, so
`ti()`'s own `np=TRUE` default never fires here), a row-wise Kronecker of the marginal
designs and penalties, and a SECOND tensor-level `scale.penalty` rescaling on top of each
margin's own.** Both terms had Stage A only until 2026-08-24 — the multi-term
mgcv-native model exercising both (ADR-206) now gives the first Stage-B `eta`
comparison; Anchor 2's MI-contrast-on-a-grid metric specifically remains open, named
in ADR-206 rather than attempted there.

### Slice 5b: the production path — `PolarisGAM` from a `ModelSpec`

- **Depends on:** Slices 2, 4, 5
- **Status:** **DONE, 2026-08-25** (ADR-208, tier 1 AND tier 3 both confirmed, CI
  run 32855338611). `analytics/gam_model.py`'s `assemble_model_design` generalises
  ADR-206's assembly to any `ModelSpec`; `fit_polaris_gam` selects its own λ via
  `select_lambdas_continuous` and fits with `penalized_irls_general`. The work
  order's §4 registered prediction (N=4 lands in ADR-199's 2-block range) is
  **REFUTED at both tiers** — `max_abs_log10_sp_diff=0.7766` (tier 1) / `0.6398`
  (tier 3). **Diagnosis corrected same-day (PR #212 review [P1]), then
  CONFIRMED at tier 3 same day too:** the discriminating measurement shows
  `mgcv`'s own criterion and ours rank `mgcv`'s point and Python's point in
  OPPOSITE order (`delta_mgcv=-0.121389`, identical at tier 1 R 4.3.3/mgcv
  1.9.1 and tier 3 R 4.6.1/mgcv 1.9.4, CI run 32874213883) — real evidence of
  an `sp`-dependent criterion discrepancy at this N=4/`ti()`-sharing-a-span
  structure, not merely a flat surface. **Slice 6 should not be designated
  until this is localised or closed** (confirming it is real is not the same
  as fixing it). See ADR-208's amendment and `docs/CONFORMANCE_LEDGER.md`.
- **Work order:** `docs/WORK_ORDER_multi_term_assembly.md` — full scope, sequencing, the
  registered prediction and two already-paid-for traps live there. **This slice entry
  exists so the routine can select it**; the work order is the specification.
- **Authorized by:** ADR-207. Before that amendment this work had no permitted form, which
  is why it reached 2026-08-24 as a work order with no slice to belong to.

**The gap, stated narrowly.** ADR-206's `assemble_multiterm_design` takes an
`RMultiTermRecipe` — `mgcv`'s own JSON payload — at fixed `sp`. Two things follow: it
cannot fit a model `mgcv` has not already defined, and it does not choose its own λ.
Everything on either side of that gap (bases, fitter, criterion, search, covariance) is
already tier-3 verified and is reused, not rewritten.

**The new measurement is free `sp` at N=4.** `select_lambdas_continuous` has been measured
against `mgcv` only on 2-block designs (ADR-199). Extending it to a multi-term design is
the one genuinely unverified step, and it is why this slice precedes slice 6: adding a
fourth basis to a stack that still cannot select its own smoothing parameters widens the
surface without closing the open question. Note also that `mgcv`'s `sp` moves from
**shared input** to **compared quantity** here, which changes its ADR-193 classification —
the `VerificationClaim` must say so.

**Scope is the three-term subset** (`cr` + numeric-`by` + `ti`), not the target's eight
terms. Slices 6 and 7 remain required for the full form, and this slice does not
anticipate them.

### Slice 5c: the REML criterion — TWO defects, Wood (2011) §3.1/Appendix B and eq. (4)

- **Depends on:** Slice 5b (ADR-208 and its amendment).
- **Status:** **DONE for both defects, 2026-08-29** (ADR-210, tier 1 AND tier 3
  confirmed identical, CI runs 33267701996/33267879635). `gam_reml_appendix_b.py`
  builds Wood's Appendix B whole (similarity transform, pivoted-QR determinant,
  the stable square root `E`); `Family.observed_information_weight` supplies
  Wood §3.2's analytic observed-Hessian weight, verified to equal exactly 1 for
  both canonical links this module defines. The eight-point fixed-`sp` spread
  against `mgcv` collapses from **3.910776** (raw, shipped) to **4.271e-07**
  (tier 1) / **0.000000 at print precision** (tier 3) — float round-trip
  precision, ~9.2 million times smaller. **The §4 registered prediction lands
  on its third branch**: fixed-`sp` closes as predicted, but free-`sp`
  selection on ADR-208's own N=4 structure does NOT (`max_abs_log10_sp_diff`
  1.0996 at tier 3, WORSE than the 0.6398 pre-fix reading) — re-diagnosed, not
  merely re-measured: under our own now-correct criterion, `mgcv`'s own
  selected point scores measurably better than our optimiser's own converged
  point, an OPTIMISER CONVERGENCE finding rather than a criterion one. See
  ADR-210 for the full measurement, the mutation-protocol table (2 of 6
  mutations caught, 4 recorded as an honest test-coverage gap), and the
  eq. (4) term-by-term audit. **Slice 6 stays BLOCKED** — see slice 5d below,
  which this finding registers.
- **Diagnosis:** `docs/RECALIBRATION_mgcv_parity_2026-08-25.md` §1 (tier 1).

> **There are two defects, found in that order and both `sp`-dependent.** Defect A is
> numerical and is the rest of this section. **Defect B is a formula error** and is
> written up in `#### Defect B` below — it accounts for essentially all of the
> residual A leaves behind. A session that fixes only A will see the gap shrink by
> three orders of magnitude and still not close; **fix both, or the §4 prediction
> cannot resolve.**

**Defect A, in one line.** `gam_reml.reml_score_general` evaluates `log|S|₊` by
forming `S = Σⱼ λⱼSⱼ`, eigendecomposing it, and cutting the null space at a fixed
relative tolerance of `1e-10`. When the λ's span many decades that cut is arbitrary,
and the score moves discretely as eigenvalues are misclassified.

**Wood names this failure mode and it is the paper's own §3.1.** *"`log|S|₊` … is the
most numerically troublesome term in the REML/ML objective."* His account, and it
matches the measurement point for point:

- The computed eigendecomposition `Ŝ₁ = ÛΛ̂Ûᵀ` has *should-be-zero* eigenvalues `Λ̂⁰`
  of typical magnitude `‖S₁‖ε_m`. As `λ₁/λ₂ → ∞` the computed determinant tends to
  `λ₁^{r₁} ∏ᵢΛ̂⁺ᵢ · λ₁^{d₁} ∏ᵢΛ̂⁰ᵢ`, and **the second factor is essentially
  arbitrary** (`d₁` = rank deficiency of `S₁`). Wood calls this **"numerical zero
  leakage."**
- His trigger condition: it *"spoils determinant calculations whenever the ratio of
  the largest strictly positive eigenvalue of `λ₁S₁` … to the smallest strictly
  positive eigenvalue of `λ₂S₂` is too great."* Our departures occur at exactly the
  points where the λ's span ≳6 decades and the spectrum's null-space gap collapses
  from ~1e10 to ~1e5.
- *"The problem vanishes for a full rank `S₁`."* Which is why every flat-λ point in
  the measurement agreed to ~7e-3 and only the spread-λ points departed.

**And Wood rules out the tolerance approach explicitly** — quote it in the ADR,
because it is the reason Anchor 8 applies here: *"re-parameterization is preferable
to simply limiting the working λ range. To keep the non zero eigenvalues of all
`λᵢSᵢ` within limits that guarantee computational stability usually entails
unacceptably restrictive limits on the `λᵢ`."*

#### What to implement — Appendix B, scoped to the determinant only

Appendix B generalises §3.1's two-term similarity transform to any number of
rank-deficient `Sᵢ`. `O(q³)`.

**Pre-step (S not formally full rank).** Symmetric eigendecomposition
`ÛΛ̂Ûᵀ = Σᵢ Sᵢ/‖Sᵢ‖_F`; let `U₊` be the columns with positive eigenvalues and set
`S̄ᵢ = U₊ᵀSᵢU₊`. Then `|S|₊ = |Σᵢ λᵢS̄ᵢ|` and that sum has full rank.

**Initialise.** `K = 0`, `Q = q`, `S̄ᵢ = Sᵢ ∀i`, `γ = {1…M}`.

**Iterate to termination at step 4:**

1. `Ωᵢ = ‖S̄ᵢ‖_F λᵢ` for `i ∈ γ`.
2. `α = {i : Ωᵢ ≥ ε·max(Ω)}`, `γ' = {i : Ωᵢ < ε·max(Ω)}`, with `ε` the **cube root of
   machine precision**. `α` indexes the dominant terms.
3. Eigenvalues of `Σ_{i∈α} S̄ᵢ/‖S̄ᵢ‖_F` give the formal rank `r` — count those larger
   than `ε̃` times the dominant eigenvalue, `ε̃` = machine precision raised to a power
   in `[0.7, 0.9]`.
4. **If `r == Q`, terminate.** The current `S` is the one to use.
5. `UDUᵀ = Σ_{i∈α} λᵢS̄ᵢ`, eigenvalues descending. `U_r` = first `r` columns, `U_n`
   the remainder.
6. Partition `S = [[A_{K×K}, B_{K×Q}], [Bᵀ, C_{Q×Q}]]`. Set `B' = BU` and
   `C' = [[D_r + U_rᵀS_{γ'}U_r, U_rᵀS_{γ'}U_n], [U_nᵀS_{γ'}U_r, U_nᵀS_{γ'}U_n]]`
   where `S_{γ'} = Σ_{i∈γ'} λᵢS̄ᵢ`. Then
   `S' = diag(I_K, Uᵀ) S diag(I_K, U)` and `|S| = |S'|`.
7. `T_α = diag(I_K, U_r, 0)`, `T_{γ'} = diag(I_K, U)`; transform
   `Sᵢ ← T_αᵀSᵢT_α ∀ i∈α` and `Sᵢ ← T_{γ'}ᵀSᵢT_{γ'} ∀ i∈γ'`.
8. `S̄ᵢ ← U_nᵀS̄ᵢU_n ∀ i ∈ γ'`.
9. `K ← K+r`, `Q ← Q−r`, `S ← S'`, `γ ← γ'`. Return to 1.

**Then take the determinant by pivoted QR on the transformed `S`** — `∏ᵢ R̂ᵢᵢ`. Wood
is explicit that QR is the right decomposition here *because it operates on columns
without mixing them*, preserving the column separation the iteration created;
*"alternative methods (Choleski or symmetric eigen) would require an additional
pre-conditioning step."*

#### Scope: build Appendix B in full, wire only the determinant — and why

**The maintainer directed the full Appendix B reparameterisation** (*"I think the
full appendix B parametrization makes sense to include, especially if we need to do
it for parity"*). The conditional is the right question and it was **measured** rather
than argued — tier 1, figures in `RECALIBRATION_mgcv_parity_2026-08-25.md` §1.2. The
measurement changes *which parts* are needed:

| Wood's motivation for the full reparameterisation | applies to us? | evidence |
|---|---|---|
| `log\|S\|₊` unstable under badly scaled λ | **YES, catastrophically** | the rank cut misreads the null space badly at a λ spread of 12 decades, which is inside `PRODUCTION_LOG10_BOUNDS`; the resulting score error is large enough to flip which of two optima looks better |
| `log\|XᵀWX + S\|` likewise unstable | **No** | naive `slogdet` tracks a diagonally-preconditioned Cholesky closely even at the worst conditioning reached. **Structural reason:** it is full rank and positive definite, so there is **no null-space decision to get wrong** — only the *generalised* determinant has one |
| β̂ unstable; §3.3's stable least squares | **No, and structurally so** | §3.3 exists for the **negative weights** Newton-based PIRLS produces. `gam_fit.penalized_irls_general` uses **Fisher scoring** (`w·(dη/dμ)²/V(μ)`, the expected weight), so weights are non-negative by construction. The measured `eta` degradation across the same λ range is ordinary conditioning loss, orders of magnitude below the determinant error |
| derivatives of `log\|S\|₊` w.r.t. `ρ` | **Not yet** | `select_lambdas_continuous` uses L-BFGS-B with a **finite-difference** gradient |

**Every figure behind that table is tier 1 and lives in
`RECALIBRATION_mgcv_parity_2026-08-25.md` §1.2, not here.** The structural claims —
Fisher scoring, the finite-difference gradient, full-rank versus generalised
determinant — are facts about the code and the mathematics rather than measurements,
and stand on their own.

**So the resolution, and it is the maintainer's direction taken on the evidence:**
**build Appendix B in full** — the similarity transform, the accumulated `Q_s`, the
pivoted-QR determinant *and* the stable square root `E` — as a self-contained,
R-free-testable component. **Wire only `log|S|₊` into `reml_score_general` in this
slice.** Everything else stays available and unused.

That is deliberately more than the determinant needs and deliberately less than a
re-pointing. The reason not to re-point now is not that the machinery is unwanted, it
is that **every tier-3 result this epic owns runs through the fitter path** —
ADR-195, ADR-206's 1.242e-10, ADR-208 — so adopting the reparameterisation through
the fit re-verifies all of them, and today there is no measured defect asking for it.
Building the component makes that adoption a later, additive, separately-measurable
step rather than a rewrite.

**Two futures that would change the answer, and both are plausible:**

1. **Newton PIRLS.** The target family is binomial/**cloglog** — non-canonical — and
   Wood recommends Newton over Fisher exactly there (*"the Newton scheme tends to
   converge faster than Fisher scoring in non-canonical link situations, an effect
   which can be particularly marked"*). Newton produces negative weights, and then
   §3.3 and the stable `E` become **required**, not optional.
2. **An analytic gradient for the outer search**, which Wood's whole method is built
   around and which needs Appendix B's derivative expressions:
   `∂log|S|/∂ρⱼ = λⱼ tr(S⁻¹Sⱼ)` and
   `∂²log|S|/∂ρᵢ∂ρⱼ = δⁱⱼ λᵢ tr(S⁻¹Sᵢ) − λᵢλⱼ tr(S⁻¹SᵢS⁻¹Sⱼ)`
   (all on transformed versions).

Build for both; adopt neither here.

#### What NOT to do

- **Do not change the tolerance.** Tightening it collapses the measured spread
  sharply (tier 1 — figures in `RECALIBRATION_mgcv_parity_2026-08-25.md` §1), which
  is what demonstrates the cause; it is still a tuned constant that would work only
  by luck of this spectrum — Anchor 8, and Wood's own paragraph above.
- **Do not touch the fitter, the bases or the search.** The defect is one term of one
  function.
- **Implement from the paper, not from `mgcv`'s source.** Same footing as ADR-196
  (Wood 2011 eq. 4) and ADR-202 (WPS-2016 eq. 7); transcription is barred by
  licensing anyway (Anchor 8's companion rule).

#### Defect B: the score uses the EXPECTED Hessian where Wood's eq. (4) uses the OBSERVED one

**Found by the maintainer, in one word: "Newton."** It is a formula error of exactly
the class ADR-196/197 already fixed once in this same function, and it is independent
of Defect A.

Wood eq. (4) builds the criterion on `H = −∂²l/∂β∂βᵀ`, the **observed** Hessian, which
Newton-based PIRLS produces as a by-product — §3.2's weights carry
`αᵢ = 1 + (yᵢ − μᵢ)(V′ᵢ/Vᵢ + g″ᵢ/g′ᵢ)`. `reml_score_general:147` uses
`weights · (dμ/dη)² / V(μ)` instead: the **expected** (Fisher) weight, Wood's
`αᵢ ≡ 1`. He flags the substitution directly:

> *"The simpler approach of using the expected Hessian in place of `H` was also
> investigated, but in simulations gave worse performance than GCV **when
> non-canonical links were used**."*

**The target family is binomial/cloglog. Binomial's canonical link is logit, so ours
is non-canonical** — Wood's warned case. `W` depends on `μ`, hence on `β̂`, hence on
`sp`, so the discrepancy is `sp`-dependent, which is the signature the epic has been
chasing since ADR-208.

**Why `eta` agreeing did not rule this out, which is the trap worth naming.** Fisher
scoring and Newton converge to the *same* penalized MLE — they differ in path, not in
fixed point. So β̂ and `eta` are right under either scheme, and every Stage-B `eta`
result the epic owns stays valid. **The criterion is still wrong**, because it needs a
Hessian Fisher scoring never computes. No amount of checking `eta` would have found
this; only comparing the criterion itself does.

**What to implement.** The score needs the observed Hessian's diagonal. Two routes,
and the choice is the implementer's:

1. **Derive `αᵢ` analytically** per Wood §3.2, needing `V′(μ)` and `g″(μ)` for each
   family/link. Exact, and it is what a Newton PIRLS would need anyway.
2. **Difference the per-observation deviance in `η`.** The terms are independent, so
   `Wᵢᵢ = ½·∂²Dᵢ/∂ηᵢ²` is a vectorised central difference. Cheap and family-agnostic,
   but carries the step-size error — the recalibration's own residual is at that
   level, so **route 2 alone cannot demonstrate closure at tier 3.**

Route 1 is the one that closes it. Route 2 is how the defect was found and is a
legitimate cross-check on route 1.

**Scope note.** This does **not** require switching the fitter to Newton PIRLS. The
criterion needs the observed Hessian; β̂ does not need to be *estimated* by Newton to
compute one. Whether to adopt Newton PIRLS as well is a separate question — Wood
recommends it for non-canonical links on convergence grounds — and it stays out of
this slice.

**Negative weights.** Under Newton with a non-canonical link the observed weights
*"need not all be positive"*. Measured here: none are negative on the synthetic case
(minimum ≈ 0.37). That is a property of this data, not a guarantee; sparser real ILEC
cells could produce them, and that is when §3.3's stable least squares and Appendix
B's `E` become required rather than available. Build `E`; do not wire it.

#### The registered prediction

> Wood §3.1's numerical-zero-leakage account is the mechanism. Implementing Appendix
> B's similarity transform and pivoted-QR determinant should collapse the fixed-`sp`
> difference `ours − mgcv` **to a constant across λ configurations spanning any
> number of decades** — a spread at or below what tightening the null-space cut
> already achieves, which is the tier-1 residual recorded in
> `RECALIBRATION_mgcv_parity_2026-08-25.md` §1. And it should bring free-`sp`
> `max_abs_log10_sp_diff` from **0.6398 (ADR-208, tier 3)** back toward ADR-199's
> 2-block range of **6.9e-04 – 9.8e-04**.
>
> **If the fixed-`sp` spread collapses but free-`sp` `sp` does not**, something else
> also differs under selection, the tolerance was only part of it, and *that* is the
> finding — it would mean the search has its own defect that the criterion fix has
> been masking.
>
> **Amended once already, and the amendment is the point.** The first version of this
> prediction assumed Defect A was the whole story. It is not: A alone leaves a
> residual that B accounts for almost exactly (§1.3 of the recalibration note). So the
> prediction now has a **third branch**, and a session must say which one it landed
> on: **A alone** shrinks the spread by ~3 orders and stops; **A + B** should close it
> to the level of the implementation's own arithmetic; **anything left after both** is
> a genuinely new finding and the most valuable outcome this slice can produce.

**All branches must be resolved against the slice's own tier-3 re-measurement, not
against the tier-1 figures in the recalibration note.** Step 1 of the sequencing
below exists to establish the tier-3 baseline first, precisely so this prediction has
a legitimate quantity to be judged against. ADR-203's reminder applies: register
against a *re-measurement*, never against a stored number.

#### Sequencing

1. **Establish the tier-3 baseline for the fixed-`sp` spread.** This is what makes
   the diagnosis citable and gives §4's prediction a legitimate quantity to be judged
   against. **It is not a bare dispatch of an existing probe** — that description was
   wrong when this slice was first written (PR #213 review [P1]). It needs three
   things: `scripts/gam_fixed_sp_score_probe.R` (exists), its Python side
   `scripts/gam_fixed_sp_score_compare.py` (exists — emits the `ours` column, the
   rank-at-tolerance readings and the corrected-cut spread), and **a new step in
   `.github/workflows/mgcv-conformance.yml`** wiring them, which does not exist yet.
   Budget for the workflow step.
2. **Implement Appendix B's determinant path**, R-free tests first: `log|S|₊` is
   invariant to an orthogonal similarity transform; it is exact for a
   known-rank synthetic `S`; it agrees with the naive path where the naive path is
   *reliable* (flat λ); and it does **not** move when λ's are spread. **Then run the
   mutation protocol in the next section** — an R-free test that passes against a
   wrong implementation is worse than no test, and this is the slice where that is
   most likely, because every one of those four invariants can be satisfied by an
   implementation that quietly skips the step that matters.
3. **Re-measure**, tier 1 then tier 3: the eight-point fixed-`sp` spread, then
   free-`sp` on the slice-5b case.
4. **Ledger rows at both tiers, an ADR, and the §4 prediction resolved in its own
   words.**

#### The mutation protocol — what "mutation-test each" means, since nothing defines it

**This slice is where the phrase has to stop being decoration.** It appeared twice in
an earlier draft of this document with no method behind it, and the repository has no
mutation-testing tooling at all — no `mutmut`, no `cosmic-ray`, nothing in
`pyproject.toml` or the `Makefile`. **Do not add one**: a whole-suite mutation runner
on a numerics repo is slow and mostly reports mutants that are numerically
indistinguishable. What is wanted is narrower and stronger.

**The protocol.** For each mutation below: apply it to the implementation, run the
R-free tests, and record **which test fails and on which assertion**. A mutation that
leaves the suite green is a hole in the tests, not a harmless variant — fix the test
and say so in the ADR. Revert each mutation before the next.

| # | mutation | what it models | must be caught by |
|---|---|---|---|
| 1 | skip the `Λ̂⁰ = 0` truncation (Appendix B step 5 / §3.1's "setting `Λ̂⁰ = 0`") | the whole point of the transform — the arbitrary `λ₁^{d₁}∏Λ̂⁰ᵢ` factor is left in | the spread-λ invariance test |
| 2 | replace the pivoted QR determinant with a plain Cholesky or symmetric-eigen determinant | Wood's stated reason for QR: it acts on columns without mixing them, so it preserves the separation the iteration built | the spread-λ test; the flat-λ test must still pass, which is what makes this mutation informative |
| 3 | use machine precision, not its **cube root**, for the dominant/subordinate split (step 2's `ε`) | a plausible misreading of the paper | the spread-λ test at large block-count |
| 4 | use a fixed `1e-10` for the rank count instead of `ε̃ = eps^[0.7,0.9]` (step 3) | reintroduces exactly the shipped defect | the known-rank synthetic test |
| 5 | skip the pre-step (`S̄ᵢ = U₊ᵀSᵢU₊`) for a rank-deficient `S` | Appendix B's stated precondition | the known-rank synthetic test, at deficient rank |
| 6 | transpose `Q_s` where it is accumulated | an orientation error that leaves `\|S\|` invariant | the `EᵀE = S` test — and **only** that test, which is why `E` must be tested on its own terms rather than through the score |

**Mutation 6 is the one that justifies building `E` in this slice at all.** `log|S|₊`
is invariant to a transposed `Q_s`, so every determinant test passes under it. Only
the square-root identity catches it — and if `Q_s` is wrong, the later adoption of the
reparameterisation through the fit inherits a silent orientation bug. Building `E`
now and testing it is what makes that adoption safe later.

**Record the protocol's outcome in the ADR as a table**, mutation by mutation, with
the failing test named. "Mutation-tested" without that table is the same unbacked
claim this section exists to retire.

#### Definition of done

**Tagged per ADR-209 decision 3, and NAMED.** A `[machine]` item names the test or
command that proves it; a `[judgement]` item names who confirms it. **The naming is
the point, not the tag** — a tag applied without a named check costs nothing, and an
item that cannot carry a name is an item with no method behind it yet. That is the
write-time failure ADR-209 exists to force. Tests marked *(new)* do not exist and are
part of this slice's work; naming them now is what makes their absence visible.

The PR body reproduces this list as a checklist with evidence per item, or an explicit
"NOT MET, because …".

- `[machine]` **Defect A:** `reml_score_general`'s `log|S|₊` uses Appendix B's
  transform and a pivoted-QR determinant, with no tuned tolerance in the path.
  → `test_logdet_s_is_invariant_to_lambda_spread` *(new)*, plus
  `test_no_bare_tolerance_constant_in_the_logdet_path` *(new)*, which asserts the
  shipped `1e-10` is gone rather than replaced.
- `[machine]` **Defect B:** the score's Hessian term uses the **observed** Hessian per
  Wood eq. (4), derived analytically (route 1) rather than by differencing — a
  finite-difference `H` cannot demonstrate closure at tier 3, because its own step
  error sits at the level being measured.
  → `test_analytic_alpha_matches_the_finite_difference_probe` *(new)*, cross-checking
  the analytic `αᵢ` against `scripts/gam_hessian_weight_probe.py`'s differenced `H`.
- `[machine]` `experience_gam_penalized.reml_score` **checked for the same defect and
  the finding recorded either way** — ADR-197 is the precedent for that check being
  worth running, and its answer is not assumed here.
  → `test_experience_gam_penalized_hessian_weight_provenance` *(new)*: asserts which
  weight that function uses, so the answer is recorded as a test rather than as prose.
- `[machine]` **Appendix B exists as a whole**, not just the determinant slice of it:
  the similarity transform, the accumulated `Q_s`, the pivoted-QR determinant and the
  stable square root `E`. `E` and `Q_s` are built and **deliberately unused** by this
  slice — the test that they are correct is their own, not the score's.
  → `test_E_transpose_E_reconstructs_S` and
  `test_Qs_similarity_transform_preserves_the_determinant` *(both new)*.
- `[machine]` **All six mutations in the protocol above applied**, each with its
  failing test recorded.
  → the protocol's own table; each mutation names the test that must catch it, and
  `test_E_transpose_E_reconstructs_S` is the only one that catches mutation 6.
- `[judgement]` **Any mutation that left the suite green is reported as a test hole
  that was then closed, not omitted.** → confirmed by the PR reviewer against the
  mutation table; a green mutation with no accompanying new test is the finding.
- `[judgement]` **A term-by-term audit of `reml_score_general` against Wood eq. (4),
  written into the ADR as a table** — one row per term of
  `V = Dₚ/(2φ) + log|XᵀWX + S|/2 − log|S|₊/2 − (p − r)·log(φ)/2`, each marked verified
  or defective against the paper. → confirmed by the PR reviewer, who checks the rows
  against the paper rather than against the author's summary of it. **The motivation:**
  ADR-196 found a missing penalized-deviance term in this function; Defect B is a wrong
  Hessian in it; Defect A is a wrong null-space cut in it — three defects in one
  function, each found after the previous was declared closed. Raised in PR #213's
  round-3 review.
- `[machine]` **Nothing is re-pointed.** `gam_fit.penalized_irls_general` still
  receives the untransformed design and penalty.
  → `tests/test_analytics/test_gam_family_conformance.py` (ADR-195) and
  `test_gam_multiterm_conformance.py` (ADR-206) pass **unchanged**, and
  `tests/qa/test_pipeline_golden.py` keeps `tests/qa/golden_outputs/` byte-identical.
- `[machine]` The eight-point fixed-`sp` spread measured at **tier 3** both before
  (step 1) and after the fix, so the improvement is a tier-3 delta rather than a
  tier-3 number compared against a tier-1 one.
  → `scripts/gam_fixed_sp_score_probe.R` + `gam_fixed_sp_score_compare.py`, dispatched
  through the new `mgcv-conformance.yml` step that step 1 has to build.
- `[machine]` Free-`sp` re-measured at tier 3, and ADR-208's refuted §4 prediction
  revisited in light of it.
  → the existing `gam_model_conformance.compare_free_sp_case` path, tier-3 dispatch.
- `[judgement]` **The §4 prediction resolved — confirmed or refuted, in those words**,
  and which of its three branches was landed on. → confirmed by the PR reviewer;
  escalated to the maintainer if the third branch (something left after both defects)
  is the outcome, because that reopens the epic's cost estimate.
- `[judgement]` Slice 6's BLOCKED note removed, or its reason restated if this does
  not close it. → the maintainer, since designating or unblocking a slice is a
  `ROUTINE_MGCV_PARITY.md` scheduling call rather than a session's.

**Two items stay `[judgement]` for a reason worth naming.** The eq. (4) audit and the
prediction's resolution are the ones a machine cannot check: a test can assert the
audit *table exists with N rows*, never that its rows are *right*. That is precisely
the limit ADR-209 states — the tagging guards against a MISSING claim, never a WRONG
one. Only the tier-3 oracle and ADR-193's two-producer rule do that.

### Slice 5d: localise the free-`sp` residual on the N=4 structure — optimiser or surface?

- **Depends on:** Slice 5c (ADR-210).
- **Status:** **DONE, 2026-08-29** — resolved TWICE, the same day, by two
  daily-dev sessions running concurrently against the same base and unaware
  of each other: **ADR-212** (PR #216, merged first) and **ADR-211**
  (PR #217). Both hypotheses were distinguished with evidence at both tiers,
  without needing the analytic gradient hypothesis 1 named as available to
  build on. The two findings are complementary — see "What the concurrent
  session found" below.
- **The gap, as stated when this slice was registered.** ADR-210 closed the
  fixed-`sp` REML criterion to float round-trip precision (both tiers) — the
  score itself was no longer in question. Free-`sp` selection on the same
  N=4, `ti()`-sharing-a-span structure still disagreed with `mgcv`'s own
  selection by `max_abs_log10_sp_diff = 0.7560` (tier 1) / `1.0996` (tier 3),
  and the discriminating measurement showed `mgcv`'s point scoring measurably
  BETTER than our optimiser's own converged point (`612.611` vs `612.663`,
  tier 1).
- **What was found.** The cheap step (re-running the discriminating
  measurement at tier 3) confirmed the tier-1 reading exactly and, since the
  fixed-`sp` spread is 0 everywhere, mechanically ruled out hypothesis (b)
  ("the two criteria disagree") — leaving purely an optimiser question. An
  interpolation sweep between the two points found a single smooth,
  monotonic surface (no barrier), refuting hypothesis 2 (genuine
  multi-modality) for this pair of points. A forward-difference step scan at
  the optimiser's own "converged" point localised hypothesis 1's exact
  mechanism: SciPy's L-BFGS-B default step (`eps=1.49e-8`) sits inside the
  noise floor `penalized_fit_and_score`'s nested IRLS solve creates
  (`_IRLS_TOL=1e-10` relative), so the "converged" point had a true residual
  gradient of `~0.55`, not the near-zero SciPy's own noisy estimate implied.
  **Fixed** by deriving `gam_reml_optimize._FINITE_DIFF_STEP = 1e-5` from
  this module's own measured noise floor (never from a comparison against
  `mgcv`) and wiring it into the one `scipy.optimize.minimize` call. Result,
  confirmed at both tiers: `mgcv`'s own criterion now ranks Python's
  default-start point within `0.0007` of its own optimum (was `0.0523`, a
  ~78x tighter agreement), `eta` agreement improves to `~8e-4` (from an
  earlier `3.7e-2`), `edf_total` agreement to `~0.015-0.018`. The raw
  `max_abs_log10_sp_diff` metric, however, is NOT fixed by this — and swings
  3.4x between tiers (`0.8777` tier 1, `0.2606` tier 3) while `eta` barely
  moves, which is itself the decisive evidence for a THIRD finding: the
  by-term's own smoothing parameter is weakly identified by this criterion
  on this fixture (moving it across a decade and a half changes the score by
  a few thousandths), so different converged runs — and even different R
  builds' own selections — land at different values along that near-flat
  direction without disagreeing about the fitted model. See ADR-212 for the
  full measurement.
- **What the concurrent session (ADR-211) found, and why it is not a
  duplicate.** Working the same slice at the same time, PR #217 approached it
  from the environment rather than the objective. Two results stand
  independently of the fix above. (1) **The blind search's own converged point
  moves with `OPENBLAS_NUM_THREADS` alone** — by-term `log10(sp)` reads
  `9.116` / `8.519` / `8.773` at 1 / 2 / 4 threads on one identical fixture,
  while a FIXED-`sp` evaluation of the same criterion moves by `~4e-10` across
  the same sweep. That is what made ADR-210's tier-1 (`0.7560`) and tier-3
  (`1.0996`) readings of the identical measurement disagree: a confound in the
  epic's own tooling, not a data-draw or `mgcv`-version artifact. It is now
  pinned in `.github/workflows/mgcv-conformance.yml`. (2) **Hypothesis 2 was
  refuted directly rather than by inference**: warm-starting
  `select_lambdas_continuous` at `mgcv`'s own point converges back to it
  (within `1e-6` tier 1, `1.09e-4` tier 3) at a BETTER score than the blind
  start reaches — so `mgcv`'s point is reachable under our own criterion, not
  structurally out of reach. That check is DIAGNOSTIC by ADR-193's mechanical
  test (`mgcv`'s own output is its input) and is never folded into
  `FREE_SP_MODEL_CLAIM`. A gradient step inside the objective's noise floor is
  precisely what lets BLAS summation order move the landing point, so ADR-212's
  mechanism and ADR-211's confound are two readings of one defect: ADR-212
  fixes CONVERGENCE QUALITY, ADR-211 fixes MEASUREMENT REPRODUCIBILITY, and
  neither substitutes for the other.
- **Out of scope, honoured:** the production grid selector
  (`experience_gam_penalized.select_lambdas_reml`) was not touched
  (PLAN Anchor 7, ADR-198 "Two searches, not one").
- **Acceptance, as met:** hypothesis 1 confirmed and fixed with a
  non-`mgcv`-tuned derivation; hypothesis 2 refuted for this structure; the
  residual `max_abs_log10_sp_diff` is now understood, not merely observed.
  **Unblocks slice 6** on the finding that the remaining `log10(sp)` gap is a
  weak-identifiability property of the model, not an unresolved optimiser or
  criterion defect — see slice 6's own restated note below. Whether
  `FREE_SP_MODEL_CLAIM`'s own primary metric should be revisited to weight
  `eta`/`edf` over raw `log10(sp)` remains a maintainer call (ADR-212
  Consequences). The follow-on robustness question ADR-211 registered stays
  open as slice 5e below, with its premise restated against the merged fix.

### Slice 5e: robustify the outer search's own convergence before scaling past N=4 blocks

- **Depends on:** Slice 5d (ADR-211 and ADR-212).
- **Status: DONE, 2026-08-30 (ADR-213).** `select_lambdas_continuous_multistart`
  (best-of-9, deterministic starts) built; measured, thread-pinned, at N=4
  (recovers a real single-start convergence failure at 4 threads — the
  reproducible improvement this slice's acceptance criterion asked for) and
  at a synthetic N=8 stress case (single-start already sufficed on this
  specific, deliberately-decoupled construction — a genuine answer, not the
  one the slice's premise anticipated). Cost stated: ~8-21x a single
  search's own function evaluations. See ADR-213 for the full measurement,
  what remains open (a covariate-SHARING N>4 structure, closer to the
  target formula's own shape, is untested), and why no mgcv comparison is
  made anywhere in this slice.
- **PREMISE RESTATED, 2026-08-30, against the merged fix.** This slice was
  registered by ADR-211 while ADR-212's `_FINITE_DIFF_STEP` fix was being
  written concurrently and had not yet landed. Every reading below marked
  PRE-FIX was taken against the old SciPy-default step and no longer
  describes the shipped default. What ADR-212 closed, and what it did not:
  - **Closed (mostly): the score gap.** PR #216's own post-fix thread sweep
    (reported in its review response; not independently re-measured here)
    has the production default landing in a `612.6101`-`612.6116` band
    across 1 / 2 / 4 threads — spread `0.0015`, against `612.6630`-`612.6760`
    (spread `0.013`) pre-fix, roughly 9x tighter, and now essentially tied
    with `mgcv`'s own `612.6108`. The original framing here — "a full log10
    decade short of a reachable, better-scoring point" — is no longer true
    of the SCORE.
  - **Not closed: the coordinate.** The by-term's own `log10(sp)` still
    moves with thread count post-fix (`9.60` / `9.61` / `10.75` at threads
    `{2, 4, 1}`), and `max_abs_log10_sp_diff` still swings across tiers
    (`0.8777` tier 1, `0.2606` tier 3, ADR-212). Whether that is worth
    chasing at all depends on the maintainer's reserved metric question
    (ADR-212 Consequences) — if `eta`/`edf` become the primary measure, much
    of this slice's motivation goes with it.
  - **Not answered at all: does one start still suffice at N > 4?** This is
    the part of the slice that survives the fix intact. The target formula
    has 13-21 blocks — more directions for a flat or weakly-identified
    pathology to hide in, not fewer — and nothing measured so far speaks to
    the search's behaviour above N=4. That makes this the live question
    before slice 7 (`select = TRUE`, which pushes the block count to 21),
    and arguably before slice 6 if `sz`'s own blocks interact with the
    by-term's.
- **What a blind, non-cheating multi-start check showed PRE-FIX (ADR-211):**
  bounds-centre + 8 uniform-random starts reached as low as 612.6149 in 9
  tries (closer to `mgcv`'s 612.6108 than the single default start's
  612.6630, but not equal to it), and 2 of 9 far-corner starts FAILED TO
  CONVERGE outright. Kept as the record of what motivated this slice; it is
  **not** a valid baseline for measuring any future fix, because the
  single-start number it was compared against has since moved. A first task
  for whoever takes this slice is to re-run that check against the current
  default.
- **A merge artifact to clear first, created by neither PR alone.** ADR-212
  refreshed the hardcoded `python_opt_log10` that
  `scripts/gam_fixed_sp_score_probe.R` and the `gam_multiterm_sp_delta_probe.R`
  workflow invocation carry (`6.69944259, 10.74980618, 3.29280772,
  3.02752645`), measured in its own session's container; ADR-211 then pinned
  `OPENBLAS_NUM_THREADS=1` — but only for the `compare` job, since the R
  probe's own work runs inside `docker run` and would not inherit it. Those
  two changes are individually correct and were written concurrently, so
  neither session could see the result: the discriminator now scores `mgcv`
  against a Python point that the pinned pipeline would not necessarily
  reproduce today. Not a defect in either ADR and not urgent — the point is
  hand-supplied by construction, and ADR-212 recorded its provenance
  (`nproc=4`, `OPENBLAS_NUM_THREADS=1`) precisely so this could be checked.
  Refresh it once under the pinned regime and record the reading, before
  using this discriminator as a baseline for anything in this slice.
- **Candidate approaches, not chosen here:** (1) multiple starts with a
  best-of-N selection (simple, cheap, the natural next thing to measure —
  ADR-211's own blind check is a first data point, not a designed
  experiment); (2) an analytic gradient built on Appendix B's own
  derivative expressions, already stated in slice 5c's text —
  `∂log|S|/∂ρⱼ = λⱼ tr(S⁻¹Sⱼ)` and the corresponding second derivative —
  built but unused there (`E`, `Q_s`). ADR-212 makes this one MORE
  attractive, not less: it removed a finite-difference step error, but the
  search still has no exact derivatives. (3) A different search algorithm
  (e.g. a trust-region method less sensitive to a near-flat direction than
  a finite-difference quasi-Newton line search).
- **Acceptance.** A measured, reproducible (thread-count-pinned) improvement
  at N > 4 blocks — the question the fix did not answer — stated against a
  freshly-taken POST-FIX baseline, never against the pre-fix numbers above,
  and with the chosen approach's own cost (extra fit evaluations) stated.
  Not a claim that `max_abs_log10_sp_diff` reaches zero: ADR-211's own
  multi-start data point and ADR-212's weak-identifiability finding both
  suggest that is not cheaply achievable on this specific landscape, and may
  be the wrong target entirely pending the maintainer's metric call.
- **DONE, 2026-08-30 (ADR-213).** Candidate (1), best-of-9 multi-start
  (`select_lambdas_continuous_multistart`), built and measured, thread-pinned,
  at two points: the ACTUAL N=4 fixture (multi-start recovers a real
  single-start convergence failure at 4 threads) and a synthetic N=8 stress
  case built by duplicating the N=4 shape onto an independent,
  covariate-DECOUPLED second draw (single-start already sufficed there at
  every thread count tested — a real finding, not the one the slice's
  premise anticipated). Cost: ~8-21x a single search's own function
  evaluations. See ADR-213 for the full measurement and every number.

  > **Acceptance criterion restated, 2026-08-30 (PR #218 review [P1]).** The
  > criterion as originally worded above — "a measured, reproducible
  > improvement **at N > 4 blocks**" — presupposes the answer. The N=8
  > measurement REFUTES that presupposition (single-start already
  > sufficed), so ticking the original wording "MET" overstates what was
  > found. **What the criterion actually became, and what this slice
  > delivers**: *answer*, with thread-pinned evidence, whether one start
  > still suffices past N=4 — which this slice does, on the one structure
  > tested (yes) — while separately demonstrating, on the exact N=4
  > structure the premise was restated against, that best-of-N is a real
  > and reproducible mitigation when it IS needed. Slice 5e is DONE because
  > the question is answered with evidence, not because the originally
  > anticipated failure mode was reproduced and fixed at N>4. A reader of
  > slice 6/7 (13-21 blocks) should take from this: N>4 robustness is
  > MEASURED on one (covariate-decoupled) structure, not settled in
  > general — slice 5f is exactly the structure that would settle more of it.

### Slice 5f: multi-start's own value on a covariate-SHARING N>4 structure

- **Depends on:** Slice 5e (ADR-213). **Not blocking** slice 6 or 7 — the
  same non-blocking relationship slice 5e itself had to slice 6.
- **Status:** READY, not designated. Registered per ADR-209 decision 1 ("a
  gap you open is closed or registered — never merely filed"): ADR-213's own
  N=8 stress case deliberately duplicated the N=4 shape onto an
  INDEPENDENT, covariate-decoupled second draw (to rule out a rank-deficient
  design after a covariate-reuse attempt failed that way) — and found
  single-start already sufficient there. That is real evidence for a
  decoupled structure, but the target formula's own 13-21 blocks mostly
  SHARE covariates (`AttdAge`, `PolYear`, factor levels across multiple
  terms, closer to `sz`'s own eventual shape than two independent copies
  are), which is exactly the structure ADR-213 did not test and flagged as
  open.
- **What to build.** An N>4 (6-8 block) structure where the additional
  terms reuse `AttdAge`/`PolYear`/`StudyYear_C` under different
  `by`-scalings or margins, without hitting the exact rank-deficiency ADR-213
  hit on its own first attempt (its own module docstring records what
  failed and why, as a starting point — a smaller `k` on the added terms,
  or terms whose column spans are argued rather than merely tried to be
  distinct, are both worth trying before another blind attempt).
- **Acceptance.** The same measurement shape ADR-213 used (single vs.
  best-of-9, thread-pinned at >=2 thread counts, cost stated) on a
  covariate-sharing structure — reporting whichever finding actually
  results (single suffices / multi-start meaningfully helps / neither
  converges reliably) is the deliverable; this is not registered with a
  predicted answer.
- **DONE, 2026-08-31 (ADR-214).** `scripts/gam_multistart_shared_covariates_diagnostic.py`
  built an N=8 design (the N=4 fixture's own `ref`+`by`+`ti` plus four
  `s(x, by=Group)` terms, two on `AttdAge` and two on `PolYear`, four
  independent binary indicators — a first two-indicator draft reusing one
  indicator across both variables was exactly rank-deficient by 2,
  SVD-confirmed, the mechanism recorded in ADR-214). At all three thread
  counts (1/2/4), single-start CONVERGED and matched best-of-9 EXACTLY
  (gap `0.000000` throughout); thread-to-thread spread was `0.000656` for
  BOTH — the smallest spread of any structure measured across slices
  5e/5f, tighter than ADR-213's own N=4 reading (0.001483/0.000006) and
  its decoupled-N=8 reading (0.001180/0.001165), not between them. **The
  acceptance criterion's own predicted range of outcomes resolves to
  "single suffices, and this structure is MORE stable than either prior
  one"** — the opposite of what "covariate-sharing compounds the
  pathology" would predict, for this specific construction. One
  structural feature persists regardless of N or covariate-sharing: the
  MI by-term (block index 1) sits exactly on the search's own upper bound
  at every reading across N=4 and both N=8 shapes — present but, on this
  structure, not destabilising. Cost: best-of-9 ~9x-15x a single search's
  own evaluations, inside ADR-213's own stated 8x-21x range. **Caveat
  named, not resolved:** this is one covariate-sharing construction
  (independent `by`-indicators), not `sz`'s own constrained
  parameterisation (slice 6) — evidence about the outer search's
  robustness, not a preview of `sz`'s own basis behaviour. See ADR-214.

### Slice 6: `bs = "sz"` — orthogonal factor-smooth interactions

- **Depends on:** Slices 2, 4
- **BLOCKED, 2026-08-25** (PR #212 review [P1], CONFIRMED at tier 3 same day);
  **RESTATED, 2026-08-29** (ADR-210): diagnosed as an optimiser-convergence
  question rather than a criterion one; **UNBLOCKED, 2026-08-29, same day**
  (ADR-212): slice 5d localised the optimiser defect to a specific,
  now-fixed finite-difference-step bug (`gam_reml_optimize._FINITE_DIFF_STEP`)
  and found the REMAINING `max_abs_log10_sp_diff` residual is a weak-
  identifiability property of the by-term's own smoothing parameter on this
  fixture (the metric swings 3.4x between tiers while `eta`/`edf` agree
  tightly and consistently at both) — not an unresolved defect a fourth
  basis's own `sp` selection would compound. The concurrently-written ADR-211
  reaches the same unblock from the other side: `mgcv`'s own point is
  REACHABLE under our criterion (a warm start converges back to it at a
  better score than the blind start reaches), so what remains is a named,
  characterised robustness question (slice 5e) rather than an unlocalised
  one — the same status slice 5 itself shipped under (ADR-206 named the
  N>2 search extension as follow-on work rather than blocking on it). **Status: READY**, same
  registration mechanism slices 5b/5c/5d used — designating it for a session
  is still a `ROUTINE_MGCV_PARITY.md` scheduling call, and per the routine's
  "one slice per session" rule this was not started the same session as 5d.

  **Stage A DONE, 2026-08-31** (ADR-215, tier 1 AND tier 3 confirmed identical,
  CI run 33353326193). `gam_basis_cr.sz_basis` —
  a single-factor construction independently re-derived from `mgcv`'s measured
  behaviour (the raw, un-rescaled per-level `cr` block tensored against a
  factor-level indicator, one shared `scale.penalty` factor, then a
  contrast-against-the-last-level constraint — NOT a transcription of
  `mgcv:::XZKr`, which has no closed-form statement in `mgcv`'s own
  documentation) — agrees with `smoothCon(bs="sz", absorb.cons=TRUE)` to float
  round-trip precision (~1e-14) on `design_X`, every `penalty_S` block and
  `rank`, on a synthetic three-level-factor case and the target formula's own
  `AttdAge` (k=13) / `PolYear` (k=6) knots at two levels (matching
  `FaceSize`/`Smoke`). `SZ_BASIS_CLAIM` declares all three quantities
  `INDEPENDENT`. **PLAN §6's own "hardest basis" prediction did not bite Stage
  A** — no iteration was needed once `mgcv`'s constraint machinery was
  instrumented and understood; see ADR-215. **Scope: single factor, no `id`**
  (every one of the target's four terms fits this exactly). **Stage B —
  a multi-term fit including an `sz` term — is NOT yet built**, registered
  below as slice 6b.

Sum-to-zero factor-smooth deviations from a reference smooth. Four terms in the target.
Expect this to be the hardest basis of the three: the constraint and reparameterisation are
where `mgcv`-specific machinery lives, and Stage A is the only place a mistake is cheap.

### Slice 6b: `sz` Stage B — a multi-term fit including an `sz` term

- **Depends on:** Slice 6 (ADR-215).
- **Status: DONE, 2026-08-31** (ADR-216, tier 1 AND tier 3 confirmed, CI run
  33393744694). `gam_model.assemble_model_design` now dispatches `basis="sz"`
  (via `TermSpec.n_levels`, an input never derived from a sample's own
  observed factor codes, Anchor 4). `gam_multiterm_sz_conformance.py`
  assembles and fits `s(AttdAge,k=13,bs="cr") + s(FaceSize,AttdAge,k=13,
  bs="sz",xt=list(bs="cr"))` — the target formula's own first `sz` term
  verbatim, PLAN Section 1 — at a fixed `sp`, agreeing with `mgcv`'s native
  fit on `eta` at `3.921e-12` (tier 1) / `3.912e-12` (tier 3), the first
  measurement, no iteration needed — the same shape ADR-206's own first
  multi-term result had. `SZ_MULTITERM_CLAIM` declares `eta` INDEPENDENT.
- **What was built.** The same pattern ADR-206 used for the `ti`/numeric-`by`
  terms: assemble a multi-term design (a reference `cr` smooth plus one `sz`
  term) via `gam_model.assemble_model_design`, fit at a fixed,
  externally-supplied `sp` per block with `penalized_irls_general`, and
  compare `eta` against a native `gam()` fit of the identical formula.
  **Not built, named rather than silently skipped:** extending slice 4 part
  B's `select_lambdas_continuous` to an `sz`-shaped block structure (one
  smoothing parameter per factor level); a model combining `sz` with
  `ti`/`by`; a model with more than one `sz` term. See ADR-216's
  "Consequences" section.
- **Acceptance — MET.** An INDEPENDENT `eta` comparison (ADR-206's own
  pattern) on a multi-term model containing at least one `sz` term, agreeing
  to a derived — not tuned — tolerance (`1e-9`, the same order ADR-206's
  `MULTITERM_CLAIM` used). Not blocking slice 7 (the same non-blocking
  relationship slice 5f had to slice 6).

### Slice 7: `select = TRUE`

- **Depends on:** Slices 4-6
- **Status: DONE FOR STAGE A AND A FIXED-`sp` STAGE B, 2026-09-01** (ADR-217,
  tier 1 AND tier 3 confirmed identical, CI run 33417357327). The at-bound
  guard collision below is FIXED (`strict=` parameter, the reviewer's own
  suggested shape). **Stage A**: `gam_select_penalty.null_space_penalty` —
  ONE basis-agnostic rule (eigendecompose the sum of a term's own existing
  penalty block(s) at their natural, unscaled magnitude; the extra penalty
  is `U0 @ U0.T` for the null-space eigenvectors) — agrees with `mgcv`'s own
  `gam(..., select=TRUE, fit=FALSE)$smooth[[i]]$S` to float round-trip
  precision on all four target-formula term archetypes (`cr`, numeric-`by`
  `cr`, `ti`, `sz`; six cases — `cr` reference x2, the `by` MI term, `ti`,
  `sz` x2), no per-basis special-casing needed.
  **Stage B**: the same three-term model ADR-206 verified, now fit with
  `ModelSpec.select=True` (7 blocks) via `gam_model.assemble_model_design`,
  agrees with `mgcv`'s native `select=TRUE` fit on `eta` to `6.164e-11`
  (tier 1) / `5.691e-11` (tier 3) — no iteration needed on either stage.
  **What remains**: extending
  `select_lambdas_continuous`/`fit_polaris_gam`'s own free-`sp` search to
  the doubled/increased block count `select=True` produces — nothing here
  reproduces PLAN §1's own headline 13→21/47.36→16.96 figures yet, since
  every case measured uses a fixed, externally-supplied `sp`. See ADR-217
  and `docs/CONFORMANCE_LEDGER.md`.

`mgcv`'s double penalty — an extra null-space penalty per smooth, so a term can shrink to
exactly zero. Takes the smoothing-parameter count from 13 to **21**, and total edf from
47.36 to 16.96 on synthetic data of the target's shape. It is a **term-selection mechanism
inside penalized likelihood**, and it is the reason `gamboost` is not a parity target.

**Known collision, filed by PR #212 review round 2 (2026-08-25) — FIXED, 2026-09-01
(ADR-217).** `gam_model.fit_polaris_gam`'s at-bound guard (added for slice 5b) raised
`PolarisComputationError` whenever the selected `log10(sp)` landed on *either*
search bound. The lower bound genuinely indicates a defect and still raises
unconditionally; the upper bound (λ→∞) is exactly what `select = TRUE` is meant to
produce for a shrunk-to-zero term, so it is now reported on the fit
(`PolarisGAMFit.at_bound`/`.at_bound_blocks`) by default rather than raised, with a new
`strict=True` parameter for the conformance/harness mode that still wants a hard raise
at either bound — the reviewer's own suggested shape
(`docs/DEV_SESSION_LOG_2026-08-25_mgcv_parity_slice5b_polarisgam.md`'s "PR #212 review
response, round 2" section).

### Slice 7b: extend the free-`sp` search to `select=TRUE`'s doubled block count

- **Depends on:** Slice 7 (ADR-217, the null-space penalty and the fixed-`sp`
  Stage-B assembly), Slice 5e (ADR-213, `select_lambdas_continuous_multistart`
  — this structure has more blocks than any free-`sp` case measured so far and
  N=4 already needed it).
- **Status: DONE, tier 1 AND tier 3 confirmed identical, 2026-09-01
  (ADR-218, CI run 33458654272).** ADR-217's own closing line named this gap and named
  its registration as "a maintainer decision, not a routine's" — the
  maintainer authorized proceeding in this session's own conversation.
  Single-start `fit_polaris_gam` disagrees badly (`max_abs_log10_sp_diff=
  5.13`, worse than any N=4 reading); a new opt-in `multistart=True`
  parameter (best-of-9, ADR-213) closes `eta` agreement 166x (to `0.0027`)
  and `edf_total` 22x (to `0.11`) while `log10(sp)` itself only tightens to
  `1.48` — a warm-start diagnostic shows the residual is optimiser
  convergence on a weakly-identified surface (`mgcv`'s own point scores
  better under our own criterion than best-of-9 blind multistart reaches),
  not a formula defect, refuting this slice's own "null-space blocks are
  the culprit" half of its registered prediction (multistart resolves them
  essentially exactly; the residual is on two EXISTING blocks instead). See
  ADR-218 for the full measurement.
- **The gap, as stated when this slice was registered.** `fit_polaris_gam`
  already calls `select_lambdas_continuous` on whatever `penalty_blocks`
  `assemble_model_design` returns, `select=True` included — there is no code
  path that refuses the doubled block count. What has never been MEASURED is
  whether that search, aimed at the 7-block structure `select=True` produces
  on the same three-term model ADR-206/217 verified (`s(AttdAge)` + `by`-MI
  term + `ti(AttdAge,PolYear)`, `2+2+3` blocks), lands anywhere near `mgcv`'s
  own free-`sp` selection under `select=TRUE` — `gam_select_multiterm_probe.R`
  (ADR-217) only ever fit at a FIXED, externally-supplied `sp`.
- **Registered prediction, before any measurement.** Slices 5c/5d/5e found
  that the N=4 (non-`select`) structure's free-`sp` search needed a
  finite-difference-step fix (ADR-212) and best-of-9 multi-start (ADR-213)
  before it reliably reached `mgcv`'s own selected point — and even then, one
  block (the `by`-term) stayed weakly identified. `select=True` does not
  change the by-term's own identifiability; it adds three more, differently
  conditioned blocks (each term's own null-space penalty) to the same
  landscape. **Prediction: single-start `fit_polaris_gam` will underperform
  `select_lambdas_continuous_multistart` on this structure at least as much
  as it did at N=4, and the null-space blocks (never exercised under free
  selection before) are the more likely place for a genuinely new
  disagreement — not the three already-verified existing blocks.** If this
  holds, `edf_total`/`eta` are the metrics to gate on (PLAN §6's own
  standing prediction), not raw `log10(sp)`. If it fails — single-start
  already suffices, or a null-space block disagrees for a structural
  reason no amount of multi-start fixes — that is the more informative
  outcome and should be reported as such (Anchor 9).
- **What this closes, if it closes:** the last piece needed to reproduce PLAN
  §1's own headline `select=TRUE` figures (13 -> 21 smoothing parameters, edf
  47.36 -> 16.96) end to end through the production path
  (`fit_polaris_gam`/`assemble_model_design`), rather than only at a fixed,
  externally-supplied `sp`.
- **Out of scope, stated up front:** the target's full eight-term structure
  (still the same three-term subset ADR-206/208/217 used); combining `sz`
  with `select=True`'s free search (slice 6b's own remaining scope, separate);
  any change to `experience_gam_penalized`'s production grid selector
  (PLAN Anchor 7, ADR-198 "Two searches, not one").

**Definition of Done, tagged per ADR-209 decision 3.**

- `[machine]` A new R probe (`scripts/gam_select_multiterm_free_sp_probe.R`)
  fits the three-term formula with `select = TRUE` and free `sp`
  (`method="REML"`, no `sp=` argument), exporting `m$sp` (7 entries),
  `eta`, `term_edf`, `edf_total` — verified by the probe's own successful
  run producing valid JSON (`Rscript scripts/gam_select_multiterm_free_sp_probe.R
  gam_select_multiterm_free_sp_probe.json` exits 0).
- `[machine]` A new Python comparator (`gam_select_free_sp_conformance.py`,
  `fit_select_free_sp_case`/`compare_select_free_sp_case`) reads only the
  shared recipe (`RSelectFreeSpRecipe`, structurally excluding `eta`/`sp`/
  `edf`) and selects its own `log10(lambda)` via `fit_polaris_gam` — proven
  by `test_gam_select_free_sp_conformance.py`.
- `[machine]` `SELECT_FREE_SP_MODEL_CLAIM` declares `eta`/`log10(sp) per
  block`/`edf_total`/`per-term edf` INDEPENDENT, gated by
  `require_parity_evidence` — proven by a passing test that constructs the
  claim and asserts no `PolarisValidationError`.
- `[machine]` Tier-1 AND tier-3 measurement recorded in
  `docs/CONFORMANCE_LEDGER.md`, both readings identical in verdict — proven
  by the ledger row itself plus the cited CI run.
- `[judgement]` The registered prediction above resolved — confirmed or
  refuted, in those words — by whoever writes the session log.
- `[judgement]` If the gap does not close in this session's bounded
  iteration budget, it is characterised with evidence and a named next
  hypothesis, registered as slice 7c UNLESS the remaining item is not a
  technical hypothesis the routine could register and work but an
  acceptance-criterion policy question — `ROUTINE_MGCV_PARITY.md` puts
  "whether to relax an acceptance criterion" under "May not decide" — in
  which case it is routed to CONTINUATION's "Open questions" as
  maintainer-reserved instead, never left as an unregistered "Open
  question" with no explicit disposition either way — confirmed by whoever
  reviews the PR. **Resolved this way**: PR #223 review [P2-2] flagged
  that the parenthetical's literal text ("registered as slice 7c") was not
  followed; the actual remaining item (whether `SELECT_FREE_SP_MODEL_CLAIM`
  should weight `eta`/`edf` over raw `log10(sp)`) is the maintainer-reserved
  case, so routing it to CONTINUATION was the correct disposition and this
  bullet is revised to say so explicitly rather than read as unmet.
- `[machine]` `.github/workflows/mgcv-conformance.yml` gains the new probe
  step, artifact entry and comparator step, `continue-on-error: true` on
  the R side (same DIAGNOSTIC contract as every other probe) — proven by the
  CI run this PR's own push dispatches.
- `[machine]` Required conformance levels 1-3 still AGREE, no regression —
  proven by the same tier-3 CI run's job summary.
- `[machine]` `tests/qa/golden_outputs/` byte-identical (`git diff` empty) —
  proven by `pytest tests/qa/`.

### Slice 7c: an analytic REML gradient for the outer search — and whether the `log10(sp)` gate is reachable at all

- **Depends on:** Slice 7b (ADR-218, which opened this gap and characterised
  it); ADR-201/202 (Wood 2011 Appendix C/D — `d_beta_d_rho`, `d_eta_d_rho`,
  `dw_drho`, `newton_working_weights`, all already INDEPENDENT-verified
  against `mgcv`); slice 5c/ADR-196 (Appendix B's stable `log|S|₊`,
  `gam_reml_appendix_b.logdet_s_plus`); ADR-212, whose `_FINITE_DIFF_STEP`
  compromise this slice would retire rather than re-tune.
- **Status: REGISTERED and DONE for Parts 0 and 2; Part 1 NOT built —
  re-scoped to slice 7d on this slice's own evidence. Tier 1, 2026-09-01
  (ADR-219).** Drafted as a proposal in the PR #223 review conversation and
  registered by the maintainer in that same conversation ("proceed with the
  slice"), the same in-session mechanism ADR-218 records for slice 7b.
  **Part 0's gate fired**: the `1e-2` gate on raw `log10(sp)` is not merely
  hard on this structure, it is ILL-POSED, so Part 1 (the analytic gradient)
  is no longer the path to it and was deliberately not built — see below and
  slice 7d. Part 2's recommendation is filed for the maintainer and **no
  committed acceptance gate was edited**.

- **What Part 0 measured (the slice's own decisive result).** At `mgcv`'s own
  free-`sp` `select=TRUE` point, the REML score's Hessian w.r.t. `rho` has
  **2 of the 7 directions carrying no resolvable curvature** (step-stability,
  confirmed at both tiers; the eigenvalue-sign count that first read "5 of 7"
  did NOT survive tier 3 — ADR-219 amendment 2). The two exceptions are `b1`
  (`s(AttdAge)`'s own existing block) and `b3`
  (`s(AttdAge,by=StudyYear_C)`'s own existing block) — **exactly the two
  blocks ADR-218 found the residual had relocated to.** Their apparent
  curvature is not merely small, it is *numerically indistinguishable from
  zero*: the diagonal second difference grows like `1/h^2` as the step
  shrinks (`b1`: `-0.00088 → -0.0032 → -0.0137 → -0.0809` across
  `h = 0.2 → 0.025`), the signature of a constant noise floor divided by
  `h^2` on a FLAT direction — not of a real curvature, and not of the saddle
  the raw eigenvalues (`-0.0087`, `-0.0035`) would otherwise suggest. The
  per-block profile says the same thing in plain units: moving `b3` a full
  decade in either direction changes the score by under `2e-4`, and moving
  it **two** decades up by `-0.0002`, against `~+1.0` for HALF a decade on
  `b5`/`b6`. **A gate demanding agreement to `0.01` decades on a parameter
  the criterion cannot distinguish across two decades is not a hard target;
  it is an ill-posed one.** No optimiser, however exact, can pin a parameter
  the objective does not resolve — which is why Part 1 was not built.

- **What Part 2 measured, and what it recommends (filed, NOT taken).** On the
  same case, the three candidate metrics behave completely differently:

  | search | `max abs log10(sp) diff` | H-weighted distance | score gap |
  |---|---:|---:|---:|
  | single-start | 5.1320 | 7.9265 | 5.9595 |
  | `multistart=True, n_starts=9` | 1.4754 | 0.0617 | 0.0141 |
  | **improvement** | **3.5x** | **128x** | **424x** |

  The committed gate reports a `3.5x` improvement for a change the
  criterion-aware metrics score at `128x`-`424x`, because it keeps measuring
  the two directions the criterion cannot resolve. **The recommendation is
  the H-weighted distance, and the reason is ADR-193, not taste:** it is the
  SAME two independent operands the existing gate compares (both sides
  selected their own `sp`), merely re-normed by our own criterion's
  curvature — so it **preserves INDEPENDENT provenance**. The score gap,
  though the sharpest-looking number, evaluates our criterion AT `mgcv`'s
  supplied point and is therefore DIAGNOSTIC/transport-flavoured — the same
  status ADR-218 correctly gave its warm-start reading, and **it must never
  become an acceptance gate.** (This slice's own independent recomputation of
  that gap, `0.014057`, reproduces ADR-218's `0.0141` — a useful cross-check
  on both.) Re-gating remains the maintainer's decision
  (`ROUTINE_MGCV_PARITY.md`, "May not decide"); ADR-219 records it as
  recommended-and-not-taken.

**The gap, stated precisely.** ADR-218's warm-start diagnostic established
that starting `select_lambdas_continuous` AT `mgcv`'s own 7-value selection,
it stays there (`max abs diff = 0.0013`) at REML score `523.6453` — `0.0141`
BETTER (lower) than best-of-9 multistart's own blind result `523.6594`.
**Our own criterion prefers `mgcv`'s answer to the one our own optimiser
finds.** So the residual `max_abs_log10_sp_diff = 1.48` is not a disagreement
about the mathematics — the bases (ADR-194/200/205/215), the null-space
penalty rule (ADR-217), the fitter (ADR-195) and the criterion (ADR-196,
Appendix B) are each independently verified and unchanged. What is left is
that a search cannot reliably locate the minimum of a function this epic has
already got right. That narrows this slice to the OUTER SEARCH, and it is the
last named piece of ADR-218's own "does not close" list.

**Part 0 — is the `1e-2` gate reachable? (run FIRST; it may end the slice.)**
Before optimising anything, establish whether `max_abs_log10_sp_diff < 1e-2`
is attainable *in principle* on this structure. Compute the REML score's
Hessian w.r.t. `rho` at `mgcv`'s own point and read its eigenspectrum — the
tool already exists and is itself `mgcv`-checked:
`gam_uncertainty_conformance.finite_difference_rho_hessian` (central
differences in natural-log lambda, compared against `mgcv`'s own
`outer_hessian` by `VcComparison`'s `own_hessian_*` fields).

  Back-of-envelope from ADR-218's own two numbers, to be CHECKED not
  trusted: `1.4754` decades is `3.397` in natural-log lambda, so if that
  whole displacement cost only `0.0141` of score, the curvature along it is
  roughly `2 x 0.0141 / 3.397² ≈ 0.0024`. A well-identified smoothing
  parameter carries REML curvature of order 1-10 in the same units. The
  estimate assumes the displacement lies along a single eigendirection,
  which it does not — which is exactly why the eigendecomposition, not the
  arithmetic, is the deliverable.

If the spectrum confirms that spread (three-ish orders of magnitude between
the stiff directions and the two residual-carrying ones), then **no optimiser
closes that gate**, because the criterion does not localise lambda in that
direction to anything like `1e-2` — and the honest close for this slice is
Part 2, not Part 1. If instead every direction is well conditioned, Part 1
should close the gate outright and Part 2 is unnecessary. **Either outcome is
a result; the slice must say which it got before proceeding.**

**Part 1 — NOT BUILT (moved to slice 7d), and Part 0 is why.** This section
is kept as written because slice 7d needs it, but the decision it produced is
recorded here: Part 0 established that the gate Part 1 was aimed at is
ill-posed, so building an analytic gradient to chase it would have been the
"burn the session on hypothesis 1" failure `ROUTINE_MGCV_PARITY.md` warns
against. **What Part 1 is still worth doing FOR** is narrower and real: the
`0.0141` score gap on the 5 identified directions, and the `converged=False`
-at-a-near-zero-gradient contradiction ADR-218 recorded. Both are genuine, and
neither is the `log10(sp)` gate. Registered as **slice 7d** below rather than
left as prose (ADR-209 decision 1).

`select_lambdas_continuous` calls `scipy.optimize.minimize(..., method=
"L-BFGS-B", options={"gtol": gtol, "eps": finite_diff_step})`
(`gam_reml_optimize.py`) with **no `jac=`**. Over 7 blocks that is 8 nested
penalized-IRLS solves per gradient, each differenced at `h = 1e-5`. Two
consequences, and they match the symptoms exactly:

- On a direction with curvature `~0.002` the true gradient near the optimum
  is tiny, so a forward difference at `h = 1e-5` returns mostly noise; the
  search stalls where signal drops below difference error — which is
  precisely "the residual sits on the two weakly-identified EXISTING
  blocks".
- `gtol = 1e-8` is far below the finite-difference gradient's own error
  floor, so the convergence test is testing noise. That is the likeliest
  explanation for ADR-218's otherwise contradictory reading: the
  warm-started fit reports `converged=False` AT a near-zero gradient.

ADR-212 already fought this at N=4 and landed on `_FINITE_DIFF_STEP = 1e-5`
as a truncation-vs-noise compromise. There is no step size that wins at
N=7; the fix is to stop differencing. For `rho_j = log(lambda_j)`, with
`S = sum_j lambda_j S_j`, `H = XᵀWX + S` and `V` as `reml_score_general`
computes it:

    dV/drho_j =  lambda_j * betâᵀ S_j betâ / (2*gamma)      # envelope theorem: the
                                                            # indirect dbetâ term vanishes
              +  0.5 * tr(H⁻¹ lambda_j S_j)
              +  0.5 * tr(H⁻¹ Xᵀ (dW/drho_j) X)
              -  0.5 * lambda_j * tr(S⁺ S_j)                # via Appendix B, never naively

- **Already built and verified:** `d_beta_d_rho`, `d_eta_d_rho`
  (`gam_derivatives.py`), `logdet_s_plus`/`appendix_b_transform` for the
  fourth term, `newton_working_weights` for `W` itself.
- **The trap this slice must NOT walk into.** `reml_score_general`'s `W` is
  the **observed-information** weight (its own docstring, slice 5c Defect
  B) — `newton_working_weights`, i.e. `alpha * w_Fisher`. But the existing
  `dw_deta`/`dw_drho` differentiate the **Fisher** weight only: their
  docstring states Appendix D "at `alpha ≡ 1`", with the `alpha` term
  dropped. Wiring `dw_drho` straight into the third term therefore yields a
  gradient that is correct for a canonical link and **silently wrong for
  `cloglog`** — the exact case this epic fits, and the exact case where
  `newton_alpha` departs from 1. The missing chain is `d(alpha)/d(eta)`,
  which needs `d³mu/d(eta)³` and `V''(mu)`; `second_deriv_mu_eta` and
  `variance_deriv` stop one order short of both. **This is new math, not
  assembly, and the slice should budget for it.**
- **The cheap check that may make it unnecessary, and should be run before
  deriving anything.** `alpha - 1` is proportional to `(y - mu)`, which has
  mean ~0, so the third term's contribution may be negligible in practice.
  Compare the analytic gradient WITHOUT the `dW/drho` term against a
  high-quality central-difference gradient at a WELL-CONDITIONED point (the
  N=4 fixture, where finite differences are trustworthy). If they agree to
  the central-difference noise floor, document the term as negligible with
  the measurement that shows it, and skip the derivation. If they do not,
  derive `d(alpha)/d(eta)`. **State which branch was taken and why** — a
  dropped term that was never measured is the kind of silent approximation
  Anchor 8 exists to prevent.

Two things follow for free if Part 1 lands: gradient cost drops from ~8
solves to ~1, so `multistart=True` stops being the 9-17x cost tradeoff
ADR-213 measured; and `gtol` becomes a meaningful stopping rule for the
first time in this epic.

**Part 2 — what the acceptance criterion should become (MEASURE, DO NOT
DECIDE).** ADR-212 and ADR-218 have now both parked the same question, and
Part 0 turns it from a matter of taste into a measurement. The framing to
avoid is "`eta`/`edf` **or** raw `log10(sp)`" — both are proxies, and
`eta`/`edf` agreeing while `log10(sp)` does not is a *symptom* of a flat
direction, not an independent reason to prefer them (it would get the right
answer here for a reason that does not generalise to a well-conditioned
structure). The geometry names two candidates directly:

- the **score gap** `V(rho_ours) - V(rho_mgcv)` under our own criterion —
  scale-free, and already what the warm-start diagnostic reports (`0.0141`);
- the **Hessian-weighted distance**
  `sqrt((rho_ours - rho_mgcv)ᵀ H (rho_ours - rho_mgcv))`, which measures the
  displacement in the units the criterion can actually resolve.

Raw `max|Δlog10 sp|` implicitly assumes every direction is equally
identified, which is the assumption `select=TRUE` breaks. **This slice may
measure both candidates on the existing fixtures and recommend one; it may
not change `SELECT_FREE_SP_MODEL_CLAIM`'s or `FREE_SP_MODEL_CLAIM`'s gate.**
That edit is the maintainer's (`ROUTINE_MGCV_PARITY.md`, "May not decide").

**Registered prediction, to be written into the session log before any
measurement.** The analytic gradient closes the SCORE gap to at or below the
objective's own noise floor (i.e. blind multistart reaches what the warm
start reaches, and `converged` stops disagreeing with a near-zero gradient),
but `max_abs_log10_sp_diff` stays O(1) because the direction is not
identified — making the Part 2 metric question decidable on evidence rather
than preference. **If instead the gate closes to `1e-2`,** the prediction is
refuted, Part 2 is moot, and that is the more valuable outcome (Anchor 9).

  **RESOLVED (ADR-219): the prediction's premise was overtaken, and its
  second clause CONFIRMED ahead of the measurement it was written for.** The
  prediction assumed Part 1 would run and be the thing that settled the
  metric question. Part 0 settled it first and more cheaply: the direction is
  not merely "not identified" as predicted, it is unresolvable to below the
  criterion's own noise floor, which is a stronger statement than the
  prediction made and is what made Part 1 unnecessary for this purpose. The
  first clause (the gradient closes the score gap) is **untested** — not
  confirmed, not refuted — and is carried into slice 7d as its own registered
  prediction rather than being quietly claimed here.

**Out of scope, stated up front.** Second derivatives / a full Newton outer
search (Wood 2011 §4's Hessian — the gradient alone is the hypothesis here);
the target's full eight-term structure; `select=True` combined with an `sz`
term; any change to `experience_gam_penalized`'s production grid selector
(Anchor 7, ADR-198 "Two searches, not one"); and changing any committed
acceptance gate (Part 2).

**Definition of Done, tagged per ADR-209 decision 3.**

- `[machine]` The `rho` Hessian at `mgcv`'s own `select=TRUE` point is
  computed and its eigenspectrum recorded in `docs/CONFORMANCE_LEDGER.md`,
  with the stiff/flat ratio stated — proven by a committed diagnostic script
  plus the ledger row. This is a property of OUR OWN criterion and needs no
  `mgcv` side; it is therefore neither parity nor transport, and the ledger
  row must say so rather than borrowing either label.
  **MET** — `scripts/gam_select_free_sp_identifiability_diagnostic.py` plus
  **three** ledger rows carrying the eigenspectrum. None of the three carries
  a provenance label, and each says why. **Stiff/flat ratio, as this criterion
  asks:** largest eigenvalue `1.6532` against the two unresolved directions'
  `|eigenvalue| <= 0.008687` — a ratio of **>= 190**. It is stated as a lower
  bound deliberately: the denominator is a noise floor rather than a curvature,
  so the ratio grows as the step coarsens (on the diagonal readings at
  `h = 0.2`, `1.5793` against `0.00088`, i.e. **~1.8e3**). That
  step-dependence is not an imprecision in the reading — it *is* the finding
  that those directions carry no resolvable curvature.
- `[judgement]` Part 0's verdict — gate reachable, or not — stated in those
  words in the session log BEFORE Part 1's result is reported.
  **MET — verdict: NOT REACHABLE.** Stated before Part 1 was considered, and
  it is what stopped Part 1 being built.
- ~~`[machine]` An analytic `dV/drho` exists, is passed to `L-BFGS-B` via
  `jac=` …~~ — **WITHDRAWN by Part 0's own gate, not silently dropped.**
  Carried verbatim into slice 7d, whose scope it now is. The withdrawal is
  the gate working as designed ("Part 0 … may end the slice"), not a criterion
  quietly failed.
- ~~`[machine]` The `dW/drho` term is either included with `d(alpha)/d(eta)`
  derived, or excluded with a committed measurement …~~ — **WITHDRAWN with
  Part 1, carried into slice 7d.** The finding that motivated it (the existing
  `dw_deta` is the FISHER weight's derivative while the score uses the
  OBSERVED weight) stands and is recorded in ADR-219 as a hazard for 7d.
- ~~`[machine]` `select_lambdas_continuous`'s existing behaviour is
  preserved …~~ — **NOT APPLICABLE: this slice changed no production search
  path at all.** `select_lambdas_continuous`, `fit_polaris_gam` and every
  conformance module are untouched; the only `src/` addition is a new,
  unreferenced-by-production module (`gam_sp_identifiability.py`).
- `[machine]` `SELECT_FREE_SP_MODEL_CLAIM`'s four quantities re-measured at
  tier 1 AND tier 3, both recorded, provenance unchanged (INDEPENDENT).
  **PARTIALLY MET — tier 1 only, and stated as such.** Re-measured at tier 1
  (`5.1320` / `1.4754`, reproducing ADR-218's tier-3 readings to 4 significant
  figures). Tier 3 NOT dispatched this session: this slice adds no production
  code path for a tier-3 run to exercise, and ADR-218's own tier-3 readings
  for these quantities are five hours old and unchanged. **The ledger rows are
  marked tier 1 and may not be cited outside the session log without a tier-3
  confirmation**, per `ROUTINE_MGCV_PARITY.md` step 2.
- `[machine]` Required conformance levels 1-3 still AGREE, no regression.
  **MET by construction and by the suite** — no production path changed; full
  suite green.
- `[machine]` `tests/qa/golden_outputs/` byte-identical — this slice must not
  touch a path any golden depends on. **MET** — `git diff` on that path empty.
- `[judgement]` Part 2's two candidate metrics measured and one RECOMMENDED,
  with the recommendation filed for the maintainer and **no committed gate
  edited** — confirmed by whoever reviews the PR. **MET** — H-weighted
  distance recommended on ADR-193 provenance grounds; `SELECT_FREE_SP_MODEL_
  CLAIM` and `FREE_SP_MODEL_CLAIM` both untouched.

### Slice 7d: the analytic REML gradient, for the score gap it can actually close

- **Depends on:** Slice 7c (ADR-219) for the scope correction; ADR-201/202
  (Appendix C/D derivative machinery); ADR-212 (the finite-difference step it
  retires).
- **Status: DONE, 2026-09-03 (ADR-220).** Carries Part 1 of slice 7c verbatim
  (kept above), with its target corrected by ADR-219. Registered rather than
  left as prose per ADR-209 decision 1.

  **The cheap check (below) FAILED**, so `d(alpha)/d(eta)` was derived in
  full — `gam_derivatives.third_deriv_mu_eta`/`variance_second_deriv`/
  `dalpha_deta`/`dw_deta_observed`/`dw_drho_observed`, each verified against
  a central difference of the function one order below it on all three
  link/family combinations this codebase defines — closing the hazard this
  slice's own entry names below, rather than routing around it.
  `gam_reml_appendix_b.dlogdet_s_plus_drho` supplies the fourth gradient
  term from Appendix B's own `E` (economy SVD), not a naive eigen-cut.
  `gam_reml_gradient.reml_score_gradient` assembles all four Wood eq. (4)
  terms and closes the cheap check from `~0.02` to `~1e-5` at the same
  point. Wired via `select_lambdas_continuous(analytic_gradient=True)`
  (SciPy `jac=True`), opt-in, threaded through
  `select_lambdas_continuous_multistart`/`fit_polaris_gam`/
  `fit_select_free_sp_case` — every existing caller's default behaviour
  verified unchanged.

  **Registered prediction, both clauses, measured on the `select=TRUE` N=7
  structure — TIER 1 (R 4.3.3/mgcv 1.9-1) AND TIER 3 (R 4.6.1/mgcv 1.9.4,
  pinned oracle digest
  `sha256:0d54c192e23c62bdc614eb5b534e04482f6cf92290e76cacb7956022cd806fd8`,
  CI run [33766634959](https://github.com/jonathancrawford05/polaris-re/actions/runs/33766634959)),
  both CONFIRMED, identical in verdict — see ADR-220 and its amendment
  1:** first clause (score gap closes to at or below the noise floor)
  **HOLDS** — tier 1 warm-start reaches `523.645314` against `mgcv`'s
  `523.645336`; tier 3 warm-start reaches `523.645315` against `mgcv`'s own
  `523.645331092` (gap `-0.000016`, the tightest reading this epic has
  produced). `multistart(9)` with the analytic gradient reaches essentially
  the same score gap as the finite-difference default at 8.4x (tier 1) to
  9.5x (tier 3) fewer function evaluations. Second clause (`converged`
  stops disagreeing with a near-zero gradient) **REFUTED by a NEW
  mechanism, at both tiers**: SciPy's own `ftol`-style stopping rule can
  fire — and report `converged=True` — while the TRUE (exact) gradient is
  large (tier 1: `3.067`; tier 3: `3.249347`) on directions not pinned at a
  search bound, a different defect from ADR-212's finite-difference-noise
  mechanism. Filed as a follow-up (slice 7f below), not fixed this
  session. See ADR-220 and its amendment 1 for the full measurement and
  provenance tables.
- **What changed about its purpose.** Slice 7c Part 0 removed the
  `max_abs_log10_sp_diff` gate from this slice's justification — that gate is
  ill-posed on the two unresolved blocks and no gradient can close it. What
  remains, and is real: (a) the `0.0141` score gap on the **5 identified**
  directions, where blind multistart demonstrably does not reach the optimum
  our own criterion prefers; (b) the `converged=False`-at-near-zero-gradient
  contradiction, which is a convergence-test defect (`gtol = 1e-8` sits below
  the forward-difference gradient's own noise floor) independent of any
  parity question; (c) the cost saving — an analytic gradient is ~1 solve
  against ~8, which would make `multistart=True` cheap enough to default.
- **The hazard ADR-219 records, so 7d does not walk into it.** The existing
  `gam_derivatives.dw_deta`/`dw_drho` implement Wood Appendix D **at
  `alpha ≡ 1`** — the FISHER working weight — while `reml_score_general`'s
  `log|XᵀWX + S|` uses the **OBSERVED** weight (`newton_working_weights`,
  slice 5c Defect B). Wiring `dw_drho` straight into the `dW/drho` term gives
  a gradient that is correct for a canonical link and **silently wrong for
  `cloglog`**, the case this epic fits. Closing that needs `d(alpha)/d(eta)`,
  hence `d³mu/d(eta)³` and `V''(mu)`; `second_deriv_mu_eta` and
  `variance_deriv` each stop one order short. Measure the term's size first
  (against a central difference at the N=4 fixture) before deriving it.
- **Registered prediction, unresolved and carried from 7c.** The analytic
  gradient closes the score gap on the identified directions to at or below
  the objective's own noise floor, and `converged` stops disagreeing with a
  near-zero gradient. `max_abs_log10_sp_diff` is **not** a success criterion
  for this slice and must not be reported as one.
- **Definition of Done:** slice 7c's three withdrawn `[machine]` criteria
  above, verbatim, plus a `[judgement]` that the score gap is reported on the
  identified subspace and never as a `log10(sp)` closure, plus the two
  preconditions below if any re-gating lands in this slice.

  - `[machine]` An analytic `dV/drho` exists, is passed to `L-BFGS-B` via
    `jac=` … — **MET.** `gam_reml_gradient.reml_score_gradient`,
    `select_lambdas_continuous(analytic_gradient=True)`.
  - `[machine]` The `dW/drho` term is either included with `d(alpha)/d(eta)`
    derived, or excluded with a committed measurement … — **MET, INCLUDED.**
    `dw_deta_observed`/`dw_drho_observed`, each function verified against a
    central difference before composition (`tests/test_analytics/
    test_gam_derivatives.py`).
  - `[machine]` `select_lambdas_continuous`'s existing behaviour is
    preserved … — **MET.** `analytic_gradient` defaults to `False`; a wiring
    test (`test_default_behaviour_is_unchanged_when_analytic_gradient_is_
    not_requested`) pins that the `minimize` call is bit-identical to before
    this slice when the parameter is not requested.
  - `[judgement]` the score gap is reported on the identified subspace and
    never as a `log10(sp)` closure — **MET.** ADR-220 and this file's own
    status block above state both explicitly; `max_abs_log10_sp_diff` is
    reported (tier 1) but never claimed as a success criterion.

- **Preconditions inherited from ADR-219 (PR #224 review), binding only if
  the maintainer accepts the re-gating.** Recorded on the slice so they cannot
  be lost between the ADR and the work:
  - `[machine]` The H-weighted distance is added to
    `SELECT_FREE_SP_MODEL_CLAIM.quantities` as a declared `ComparedQuantity`
    naming both producers, so `require_parity_evidence` and
    `evidence_markdown` cover it, **before** it gates anything.
  - `[machine]` The weighting Hessian is evaluated at **our own** selected
    point, not at `mgcv`'s. Both operands are already independent, but
    weighting at `mgcv`'s point lets its payload re-enter through the norm;
    our own point closes that channel. Expect the numbers to move — measure by
    how much and report it, rather than assuming the two curvatures agree.
  - **NOT APPLICABLE this slice** — re-gating did not land in slice 7d; both
    preconditions remain slice 7e's own scope, unaddressed here.

### Slice 7e: re-gate on `eta`/`edf`, with the H-weighted distance as companion

- **Depends on:** Slice 7c (ADR-219 + amendment 1) for the evidence and the
  decision; slice 7d only if the maintainer wants the score-gap column too.
- **Status: DONE — primary re-gate CONFIRMED tier 1 AND tier 3, 2026-09-04
  (ADR-221 + amendment 1).** The maintainer accepted the re-gating (ADR-219
  amendment 1, decision 4) **with the metric changed from what ADR-219
  originally recommended**: not the H-weighted distance as primary.
  `gam_select_free_sp_conformance.compare_select_free_sp_case`'s `agrees` is
  now `eta`/`edf` (`< 2e-2`/`< 1.0`, both derived — see ADR-221); the old
  `log10(sp)`-only gate is preserved as `agrees_log10_sp`, never deleted, so
  every reading is legible under both. Discriminates a real choice: the
  module's own single-start default still fails the new gate exactly as it
  failed the old one; only `multistart=True` passes. Every prior committed
  slice 7b/7d reading (8 rows, both tiers) re-stated under both gates:
  `agrees_log10_sp` reads False on every row ever measured on this fixture;
  `agrees` reads True on exactly the multistart rows, at both tiers —
  **CI run 33870429467 confirmed the `SELECT_FREE_SP_MODEL_CLAIM` table
  identical in verdict at tier 3.** The H-weighted companion (slice 7c) is
  now ALSO measured at each search's own converged point, not only at
  `mgcv`'s (the DoD's own precondition) — a real, non-negligible shift found
  in both directions. **That same tier-3 dispatch found and fixed a real
  robustness bug** in the new own-point companion code (an uncaught
  `PolarisComputationError` on a finite-difference-perturbed point near
  multistart's own converged rho, masked at the job level by an existing
  `continue-on-error: true`); single-start's own-point reading is confirmed
  at both tiers. **A second, independent tier-3 dispatch after the fix
  (run 33871712927) confirmed the fix works and that multistart's own-point
  non-convergence is a genuine, reproducible property of this fixture on
  the pinned oracle** (bit-identical failure, `deviance 987.13`, on both
  post-fix tier-3 runs) — not a code defect, and not chased further per the
  routine's own discipline. See ADR-221 + amendments 1-2 and
  `docs/CONFORMANCE_LEDGER.md`.
- **What changes.** `SELECT_FREE_SP_MODEL_CLAIM`'s (and, if the maintainer
  extends it, `FREE_SP_MODEL_CLAIM`'s) acceptance gate moves from
  `max |Δ log10(sp)| < 1e-2` to a gate on **`eta` and `edf`**, with the
  H-weighted distance reported alongside as the `sp`-space companion — there to
  catch a surfaces-agree-but-parameters-diverge case whose cause is *not*
  flatness. Rationale: provenance constrains what MAY gate; it does not
  establish what SHOULD. Polaris is a pricing engine, and what a user needs is
  whether the fitted surface matches, which is `eta`/`edf`.
- **THE CONSTRAINT THAT GOVERNS THIS SLICE (ADR-219 amendment 1).** `mgcv`
  parity is intended as a **marketing benchmark**. Changing an acceptance
  criterion to one the engine passes more easily, in service of a claim that
  will be marketed, is structurally what Anchor 8 forbids — *even though this
  change is correct on the merits.* This slice is therefore only legitimate if
  it **narrows the claim rather than loosening the measurement**, and it must
  fail loudly rather than quietly if that inverts.
- **Out of scope:** any change to conformance levels 1-5 themselves; level 4's
  standing DISAGREE (ADR-190) is untouched and must stay visible.

**Definition of Done, tagged per ADR-209 decision 3.**

- `[machine]` The new gate's quantities are declared on the claim as
  `ComparedQuantity` entries naming both producers, covered by
  `require_parity_evidence`, with `evidence_markdown` deriving the headline —
  **before** anything gates on them.
- `[machine]` The H-weighted companion's weighting Hessian is evaluated at
  **our own** selected point (slice 7d precondition 2), and the shift from
  `mgcv`-point weighting is measured and reported, not assumed negligible.
- `[machine]` Every prior committed reading is **re-stated under both the old
  and the new gate**, in the ledger. A gate change that silently reclassifies
  historical `agrees=False` rows as passing is indistinguishable from tuning;
  showing both columns is what makes it auditable.
- `[judgement]` **The claim sentence is narrower than the one it replaces**,
  names the quantity, the tolerance and the structure measured, and is written
  before the code (§3.2). If the new sentence is broader than the old one, the
  slice has failed and must stop.
- `[judgement]` **No unqualified "mgcv parity" claim is produced anywhere** —
  not in the ADR, the ledger, the README, or any marketing-facing artefact
  derived from them. Conformance level 4 genuinely DISAGREES (ADR-190); an
  unqualified claim would be refuted by our own committed ledger, which is the
  worst possible way for a public claim to fail.
- `[machine]` Tier 1 AND tier 3, both recorded, both agreeing in verdict.
- `[machine]` `tests/qa/golden_outputs/` byte-identical.

### Slice 7f: SciPy L-BFGS-B's `ftol`-based early exit near a bound-active corner

- **Depends on:** Slice 7d (ADR-220), whose own measurement found this.
- **Status: DONE, 2026-09-05 (ADR-222) — and the gap is NOT closed, which is
  the slice's reported result rather than a shortfall in it.** All three of
  ADR-220's candidates were evaluated. Candidate 1 (a tighter `factr`) is
  **REFUTED at the stall ADR-220 named**: `1e7`, `1e2` and `1.0` give identical
  `nfev = 42`, identical score `524.788031` and the identical residual
  `2.086049` — a `1e7`-times tighter threshold buys not one extra iteration, so
  the `ftol` test is not the binding constraint. The contrast that isolates
  what is: a plain re-entry from that same point at the SAME `factr` improves
  the score by `1.110350`. **The exit is state-governed, not
  threshold-governed.** Candidate 2 (restart) is a **real but PARTIAL
  mitigation**, shipped opt-in as `max_gtol_restarts`: score `524.788031` →
  `523.677681`, KKT residual `2.086` → `0.489`, for ~27 extra evaluations.
  Candidate 3 (`multistart=True`) stands as the practical answer today.
  **ADR-220's registered prediction — that candidate 2 closes the gap outright
  — is REFUTED**, and the reason is finding 3: the failure was never the
  stopping rule. The inner penalized IRLS does not converge in a neighbourhood
  of the stall, so `_REJECTED_SCORE` puts a `1e10` cliff where the line search
  probes, and it cannot reach the descent that demonstrably exists further out
  (`-1.59e-02` at `t = 1e-1`). Re-aimed at that cause as **slice 7g** below.

**The gap, stated precisely.** With the EXACT analytic gradient supplied via
`jac=True` (slice 7d), a blind single-start `select_lambdas_continuous` on
the `select=TRUE` N=7 structure reports `converged=True` at a point whose
true gradient norm is `3.067` on directions not pinned at a search bound.
SciPy's own `message` names the mechanism: `CONVERGENCE: RELATIVE
REDUCTION OF F <= FACTR*EPSMCH` — an `ftol`-style rule, not the `gtol` the
caller set. Two of the seven blocks sit at `PRODUCTION_LOG10_BOUNDS`'s upper
bound (`12.0`) at that point; the line search appears to stall near that
bound-active corner. **Different in kind from ADR-212's own
finite-difference-noise defect** (that one supplied a noisy gradient
estimate near a genuine optimum and was fixed by deriving a larger step;
this one supplies the mathematically exact gradient and the optimiser still
exits early, for a reason internal to L-BFGS-B's own bound handling — no
step size can fix it).

**Why this is not yet chased further.** ADR-220's own session found and
precisely located this in its first pass (this is a `MEASUREMENT (own
criterion)` finding, no `mgcv` comparison needed to demonstrate it) but did
not test any fix, per the routine's "never burn the whole session on
hypothesis 1" — three named candidates, none evaluated, is a legitimate
stopping point for one session.

**Three candidate directions, named but not tried:**

1. A tighter `factr` (SciPy's L-BFGS-B parameter controlling the `ftol`
   threshold) — cheapest to try, risks slowing convergence on well-behaved
   problems if set globally rather than per-call.
2. Detect a bound-active `ftol` exit and restart from that point with a
   fresh `minimize` call (or a different method) — more code, no risk to
   the well-conditioned case.
3. Accept it as a property of L-BFGS-B on this problem shape and rely on
   `multistart=True` (already measured, ADR-220: `multistart(9)` with the
   analytic gradient does NOT hit this failure mode on the same fixture) —
   no new code, but leaves single-start `analytic_gradient=True` alone
   unreliable near a bound.

**Registered prediction.** Candidate 2 (restart after a detected `ftol`
exit with an active bound) closes the gap outright, because ADR-220's own
warm-start reading shows the true optimum IS reachable under this
criterion; candidates 1 and 3 are mitigations, not closures — a smaller
`factr` still permits an early exit given a poorly-scaled step, and
`multistart=True`'s own cost (measured, ADR-213: 9-17x a single search) is
the reason a genuine fix is worth having.

**Definition of Done, tagged per ADR-209 decision 3.**

- `[machine]` The candidate fix is implemented and the SAME blind
  single-start case from ADR-220 (`select=TRUE` N=7, bounds-centre start,
  `analytic_gradient=True`) no longer exits via `ftol` with a true gradient
  norm above the objective's own established noise floor.
- `[machine]` `select_lambdas_continuous`'s existing behaviour is preserved
  for every caller not opting into the fix (same discipline as
  `analytic_gradient`/`multistart` before it).
- `[judgement]` If none of the three candidates closes the gap outright,
  the session says so and characterises what remains, rather than reporting
  a partial mitigation as a closure.
  **MET — and this is the criterion that applied.** ADR-222 reports candidate 1
  refuted, candidate 2 partial, candidate 3 unchanged, and characterises what
  remains (finding 3) rather than presenting the `2.086 → 0.489` improvement as
  a closure.
- `[machine]` `tests/qa/golden_outputs/` byte-identical. **MET** — `git diff` on
  that path empty; no golden's path is touched.

*(First `[machine]` criterion — "the same blind single-start case no longer
exits via `ftol` with a true gradient norm above the objective's own
established noise floor" — is **NOT MET**, deliberately and reportedly. The
residual falls to `4.889e-01`, which is not below any noise floor. The
`[judgement]` criterion above is what governs that outcome.)*

### Slice 7g: the inner IRLS's non-convergent neighbourhood, and `_REJECTED_SCORE`'s cliff

- **Depends on:** Slice 7f (ADR-222), whose measurement located this.
- **Status: DONE for direction 1, tier 1, 2026-09-07 (ADR-224) — and it is a
  MIXED result, reported as such rather than oversold.**
  `penalized_irls_general` gains an opt-in `step_halving` parameter
  (default `False`, every existing caller unaffected — see the ADR for why
  opt-in, not default-on, is the correct scope). **What it fixes, exactly
  as registered:** on the ACTUAL `select=TRUE` N=7 fixture, the
  central-difference probe's own non-convergent neighbours (`h=1e-1` and
  `h=1e-5` around the restart plateau) now converge, and the restart
  plateau's own KKT residual collapses `0.049335 -> 0.001125` (~44x) — the
  mechanism ADR-222 located (`penalized_irls_general` failing at
  neighbouring trial points, walling the line search behind
  `_REJECTED_SCORE`) is closed. **What it does NOT do:** on
  `SELECT_FREE_SP_MODEL_CLAIM`'s own eta/edf-vs-`mgcv` gate (ADR-221), the
  single-start configurations' agreement gets WORSE with `step_halving=True`
  (`max_abs_eta_diff` `0.0632 -> 0.4460` with the analytic gradient), not
  better — `step_halving` reaches a genuine KKT stationary point reliably,
  but on this non-convex, multi-modal criterion that point is not
  necessarily the one closest to `mgcv`'s own selection. Multistart
  configurations (already the production recommendation) are unaffected
  either way (`eta` diff unchanged at the `1e-4` level). **A real finding
  about a real hazard, not a regression in this slice's own scope**: the
  KKT-residual claim (`MEASUREMENT (own criterion)`, ADR-193/VERIFICATION_
  STANDARD.md §2.1) and the eta/edf-vs-`mgcv` claim (INDEPENDENT) are two
  different axes, and this slice closes the first without closing — and for
  single-start, worsening — the second. See ADR-224 for the full measurement
  and `docs/DEV_SESSION_LOG_2026-09-07_mgcv_parity_slice7g_step_halving.md`.

**The gap, stated precisely.** At the point where a restarted analytic search
stalls on the `select=TRUE` N=7 structure, `penalized_irls_general` **fails to
converge** at neighbouring trial points — measured at `h = 1e-5` in a central
difference and at `t = 1e-5` along the descent direction. Those points are
scored `_REJECTED_SCORE = 1e10` against a true score of `~523.7`, so L-BFGS-B's
line search meets a `1e10` cliff exactly where it probes, and cannot reach the
descent that measurably exists further out (`-1.591e-02` at `t = 1e-1`,
`-4.678e-03` at `t = 1e-2`). This is **not** a stopping-rule problem: ADR-222
refuted `factr` across seven orders, and SciPy's `ftol` message is a true
report that the line search achieved no reduction.

**RE-SCOPED 2026-09-05 (ADR-222 amendment 1), and the two directions are no
longer equal.** The maintainer raised this slice's priority conditional on it
"objectively moving us towards a prod-ready solver", and that condition
separates them:

1. **PROMOTED — make the inner fit more robust at these `lambda`.**
   `penalized_irls_general` gives up after 100 iterations; step-halving, or
   warm-starting each trial point from the previous one's coefficients, may
   carry it through. **This is the direct analogue of `mgcv`'s own `irls.reg`
   and `mgcv.half` controls, and it is a prerequisite for ANY outer method,
   the slice-8 Newton included** — which is what earns it the priority. Changes
   an inner solver every caller shares, touches ADR-195's verified fitter, so
   Anchor 7 applies.
2. **DEMOTED to a fallback — replace the constant `_REJECTED_SCORE` with a
   barrier that grows from the last good score.** It steers L-BFGS-B's line
   search instead of walling it — but L-BFGS-B is the component slice 8
   REPLACES, so this buys robustness for a solver we would be retiring. Cheap
   and better contained; take it only if slice 8 is deferred.

**Registered prediction (superseded by ADR-222 amendment 1's re-scoping,
kept for the record).** This text predates the re-scoping that promoted
direction 1 and demoted direction 2 to a fallback (see above) — it was
written when the two directions were still equally weighted, and it is
about direction 2, which was NOT attempted this session (direction 1 alone
already met the Definition of Done below; direction 2 stays a fallback for
if slice 8 is deferred, per its own text above).

**Definition of Done, tagged per ADR-209 decision 3 — direction 1, ADR-224.**

- `[machine]` MET. The stall's KKT residual on the same N=7 case, re-measured
  after the change: the restart plateau's own `max|g^P|` collapses
  `0.049335 -> 0.001125` (~44x); direction 1 (`step_halving=True`) is the
  change taken.
- `[machine]` MET. The N=4 control's own score and residual are re-measured
  before/after: score moves `612.6100526 -> 612.6132599` (`+0.0032`),
  `max_abs_eta_diff` (vs `mgcv`) `8.444e-04 -> 2.306e-03` — both tiny,
  reported rather than hidden; consistent with this block's own
  already-established weak identifiability (ADR-212), not a new defect.
- `[machine]` MET. `tests/qa/golden_outputs/` byte-identical (`git diff`
  empty) — expected, since no golden exercises `step_halving=True`.
- `[judgement]` MET, restated for what was actually found: the residual
  DID move materially (the `[machine]` criterion above), so the session did
  not stop at "characterise, don't attempt". But the mixed result on
  `SELECT_FREE_SP_MODEL_CLAIM` (reported in the STATUS above) means this is
  reported as a real, narrow fix with a real, named limitation — not as a
  step towards closing the eta/edf-vs-`mgcv` gap, which needed its own
  separate characterisation rather than being assumed to follow.

### Slice 7h: evaluate the penalty quadratic form as a sum of squares

- **Depends on:** ADR-222 amendment 2, which measured it.
- **Status: DONE, tier 1 AND tier 3 both confirmed, 2026-09-06 (ADR-223 +
  amendment 1, CI run
  [34034428064](https://github.com/jonathancrawford05/polaris-re/actions/runs/34034428064)).**
  `gam_reml.reml_score_general` now evaluates the penalized deviance's
  quadratic form via `penalty_block_square_roots`, threaded through
  `gam_reml_optimize`'s search loop (computed once per search, not per
  evaluation). Reproduces ADR-222 amendment 2's own diagnostic numbers on
  the actual production path (score thread-spread at `mgcv`'s own point:
  `7.250e-06 -> 4.775e-12`; ADR-222 amendment 2's own diagnostic-replica
  numbers unchanged, since that script re-implements both forms and never
  called the production function). **Required conformance levels 1-3 AGREE
  at tier 3 — no regression**; level 5 AGREES; level 4 DISAGREES, unchanged
  and permanently expected (ADR-190). `SELECT_FREE_SP_MODEL_CLAIM`
  re-measured at both tiers: the production-recommended configurations
  (`multistart=9`, with or without the analytic gradient) agree at both
  tiers, matching this epic's last tier-3 reading of the identical cell
  before this fix (`5.460e-03` then, `5.444e-03` now — effectively
  unmoved). Single-start alone disagrees at both tiers, as before. One cell
  (single-start + analytic gradient) reads a DIFFERENT verdict between tiers
  (`False` at tier 1, `True` at tier 3) — a tier-sensitive single-start
  reading, the same pre-existing instability class ADR-211/212/222 already
  documented, not evidence of a defect in this fix; the production path
  (`multistart=True`) is stable across both readings. See ADR-223 +
  amendment 1 for every number, including an incidental finding (this fix
  appears to also resolve, on one fixture, the noise-floor defect
  `_FINITE_DIFF_STEP` was sized against — not investigated further, no
  production default changed).
- **START HERE:** `scripts/gam_penalty_sqrt_form_diagnostic.py` already
  contains the reference `block_sqrt` (symmetric eigendecomposition, negative
  eigenvalues clipped, relative rank cut at `1e-14`) and BOTH measurements
  below — the accuracy comparison against `float128` and the thread-axis
  spread. Re-run it first to reproduce the baseline, then port `block_sqrt`
  into `src/`. The companion diagnostics
  (`gam_reml_term_decomposition_diagnostic.py`,
  `gam_penalty_cancellation_diagnostic.py`,
  `gam_penalty_float128_precision_diagnostic.py`) re-measure the first
  `[machine]` criterion directly. All take the payload from
  `Rscript scripts/gam_select_multiterm_free_sp_probe.R probe7.json`.

**The gap.** `reml_score_general` evaluates the penalized deviance's penalty
term as `coef @ penalty @ coef`, forming `S = sum_j lambda_j S_j` first. At the
`lambda` spreads this structure selects (thirteen decades), forming `S beta`
sums intermediates of magnitude `1.05e+12` to produce a result of magnitude
`174` — **ten digits of cancellation.** The resulting `~1e-4` error is
deterministic in `beta` but DISCONTINUOUS in it, so the `~1e-15` differences
`beta` acquires from BLAS summation order move the score by `~1e-5`. That is
**100% of the criterion's measured cross-thread spread** (ADR-222 amendment 2).

**The change.** `beta' S_j beta = ||L_j' beta||^2` for `S_j = L_j L_j'`, so
evaluate `sum_j lambda_j ||L_j' beta||^2` — a sum of squares, no cancellation,
no large intermediates. Measured: thread spread `1.037e-04 -> 1.954e-13` at
spread 11, and `1.450e-05 -> 1.137e-13` at `mgcv`'s own point. **Nine orders.**

**The limitation, which must be stated wherever this is reported.** It is **not
more accurate** — against `float128` it is slightly WORSE (`1.989e-04` against
`6.823e-05` at spread 11). It makes the criterion STABLE, not RIGHT. Accuracy
needs slice 8's reparameterisation. Reproducibility and accuracy are different
properties with different fixes, and the maintainer's convergence definition
targets the first.

**Definition of Done, tagged per ADR-209 decision 3.**

- `[machine]` The score's cross-thread spread re-measured at all four spreads of
  ADR-222 amendment 2's table, before and after.
- `[machine]` The per-block square roots are computed once per fit, not per
  evaluation, and the cost change is measured and reported.
- `[machine]` `SELECT_FREE_SP_MODEL_CLAIM` re-measured tier 1 AND tier 3 — this
  changes the criterion's value at the `1e-4` level, so every committed reading
  on a wide-spread structure moves and must be RE-STATED, not assumed stable.
- `[machine]` `tests/qa/golden_outputs/` — expected byte-identical (no golden
  exercises this path), and verified rather than assumed.
- `[judgement]` Reported as a REPRODUCIBILITY fix and never as an accuracy one.
- `[machine]` **Record the criterion's noise floor `ε_f`, before AND after, and
  commit both.** This slice is the ONLY natural moment to capture it: 7h is
  what moves `ε_f` (measured `~1e-4` before, `~1e-13` after — nine orders), and
  **both thresholds in `docs/PROPOSAL_convergence_certificate.md` §6 are derived
  from it.** The maintainer deferred those two numbers (2026-09-05) explicitly
  until a post-7h `ε_f` exists; if this slice ships without recording it, the
  convergence decision is deferred again for want of a measurement, and someone
  has to re-run 7h's own before/after to get it. `ε_f` is the spread of the
  score under perturbations that are mathematically no-ops — the BLAS thread
  count sweep this epic already uses, i.e.
  `scripts/gam_penalty_sqrt_form_diagnostic.py`'s second table.

**Out of scope.** The reparameterisation (slice 8); and `log|X'WX+S|`'s own
inaccuracy (measured at `2.4e-06` under a random orthogonal similarity, and
thread-DETERMINISTIC, so not a reproducibility defect).

### Slice 7i: re-justify `_FINITE_DIFF_STEP`, or retire it — registered by PR #229's automated review

> **DONE, 2026-09-08 (ADR-225).** Re-measured directly against the analytic
> gradient (slice 7d's `reml_score_gradient`), not only a central-difference
> cross-check, on both regimes the scope below names: a committed
> well-conditioned toy problem (SciPy's un-derived default ~11x more accurate
> there, reproducing PR #216's previously uncommitted finding) and the SAME
> N=4 fixture `_FINITE_DIFF_STEP` was derived on, at a wide (11-decade)
> synthetic spread (SciPy's default's own error EXCEEDS the true gradient's
> magnitude there; `1e-5` stays under 0.4% of it). **Re-confirmed, not
> changed**: moving the constant either direction costs more than it gains.
> The registered prediction ("post-7h, some fixture no longer needs the
> wider step") is REFUTED — the forward-difference-stable region at large
> `lambda` spreads narrowed, not widened, post-7h; slice 7h fixed
> thread-reproducibility, a different property from the noise floor this
> constant guards against. Two new committed, deterministic tests restore
> the lost discrimination. See ADR-225 for the full measurement.

- **Depends on:** slice 7h (ADR-223), which is what created this gap.
- **Status: REGISTERED, not started.** Raised by PR #229's automated review
  [P1]: slice 7h's own fix removed the noise floor
  `TestFiniteDiffStep::test_default_step_reports_spurious_convergence_on_the_near_flat_fixture`
  existed to demonstrate — post-fix, that test and
  `test_finite_diff_step_default_avoids_the_spurious_convergence` now assert
  the IDENTICAL property (`norm(grad) < 0.05`) on the IDENTICAL fixture from
  the IDENTICAL starting point, differing only in `eps`. **The
  `_FINITE_DIFF_STEP = 1.0e-5` production override in
  `gam_reml_optimize.py` now ships with no test in this repository in which
  it changes any outcome** — its only surviving justification is PR #216's
  own review note about a *different*, uncommitted, well-conditioned
  fixture where it was measured to cost a digit of accuracy, which is not
  pinned by any committed test either.
- **The registered ask, verbatim from the review:** "either re-point the
  historical test at a fixture where the ADR-212 defect still reproduces
  (restoring the discrimination), or delete it as superseded and register
  `_FINITE_DIFF_STEP` re-justification as a 1st-order follow-up carrying the
  across-fixture measurement ADR-223 says it needs." This slice is that
  registration — explicitly 1st-order (a direct follow-up of slice 7h's own
  measurement, not a general methodological note), correcting the
  originating session log's own 2nd-order tag, which the review named as
  the mechanism letting an unexamined production default sit unexamined.

**Scope.** A committed fixture (or a small family of them) spanning the
`lambda`-spread regimes this module's own callers actually reach in
production (the target formula's N=4/N=7 structures at minimum), measuring
`_FINITE_DIFF_STEP`'s own effect on gradient accuracy and search outcome at
each — not a single point, since PR #216's own finding was that the
trade-off runs in OPPOSITE directions on different fixtures (protective on
a badly-conditioned one, costly on a well-conditioned one). **Registered
prediction:** post-slice-7h's own noise-floor reduction, at least one
previously-badly-conditioned fixture no longer needs the wider step at all
— test this directly rather than assume the pre-7h trade-off still holds
unchanged.

**Definition of Done, tagged per ADR-209 decision 3 — DONE, ADR-225.**

- `[x machine]` At least one committed fixture where varying `finite_diff_step`
  changes a measured outcome (gradient accuracy, or search convergence),
  demonstrating `_FINITE_DIFF_STEP`'s own production value is doing
  something on SOME committed test, not zero. **Met:** two new
  `TestFiniteDiffStep` tests (`test_gam_reml_optimize.py`), both referenced
  against the analytic gradient — a well-conditioned toy (SciPy default
  ~11x more accurate) and the N=4 fixture's own wide-spread point (SciPy
  default's error exceeds the true gradient's magnitude; production stays
  under 0.4%).
- `[x machine]` The N=4/N=7 structures' own post-7h noise floor measured
  directly (re-run `scripts/gam_penalty_sqrt_form_diagnostic.py`'s own
  thread-sweep methodology at each), and `_FINITE_DIFF_STEP` re-derived from
  that measurement if it changes, per the same "derived, not tuned"
  discipline ADR-212 originally used. **Met:**
  `scripts/gam_penalty_sqrt_form_diagnostic_n4.py` (new) reproduces ADR-223's
  thread-reproducibility gain at N=4 (~134,000x at the wide point); a direct
  forward-difference step scan at the production search's own converged
  point shows the stable region NARROWED post-7h, not widened — a different
  property (noise floor) from what slice 7h fixed (thread reproducibility).
- `[x judgement]` Either the current value is re-confirmed with a citing test,
  or a new value is derived and the production default changes with its own
  before/after measurement — never silently left as a now-uncited magic
  number. **Met:** re-confirmed, unchanged — moving the constant either
  direction costs more than it gains (docstring in `gam_reml_optimize.py`
  extended with the derivation).

**Out of scope.** Building a general-purpose adaptive step-size selector;
revisiting `analytic_gradient`'s own default (unaffected — it needs no
finite-difference step at all).

### Slice 8: the Wood-shaped outer solver — reproducibility by construction

- **Depends on:** slice 7d (the analytic gradient); slice 7g direction 1 (a
  robust inner PIRLS is a prerequisite); ADR-222 amendment 1 for the
  measurement that motivates it.
- **Carries the convergence decision.**
  `docs/PROPOSAL_convergence_certificate.md` (PROPOSED, binds nothing) is where
  `converged` gets re-pointed, and it is staged to land here: this slice
  computes the Hessian anyway for its Newton step, which makes the
  certificate's second-order test exact and near-free instead of an `O(N²)`
  finite-difference add-on. **Two maintainer numbers are owed before it can be
  adopted** — the relative stationarity tolerance and the curvature-to-noise
  ratio (proposal §6) — both derived from the `ε_f` that slice 7h's DoD now
  requires be recorded.
- **SLICE 8'S FIRST TASK, added by maintainer decision 2026-09-14: re-measure
  the projected-gradient plateau.** The thresholds above were deferred until
  `ε_f` existed; it now does (`~6.8e-13`, ADR-223) and they are STILL not
  ratifiable, because `ε_f` was necessary but not sufficient. The second input
  — the plateau the **restricted** projected gradient actually reaches under
  the **post-7h** criterion — has never been measured: slice 7f's `2.040e-04`
  (N=4) and `4.9e-01` (N=7) readings predate 7h's change to the criterion AND
  were taken on the unrestricted gradient, so neither calibrates the test the
  proposal actually specifies.
  - `[machine]` Re-run the plateau on the post-7h criterion, **restricted to
    the identified subspace** (§3 Part 2), on the N=4 control AND the N=7
    structure. Cheap here specifically: this slice computes the Hessian for its
    Newton step, so the restriction is nearly free.
  - `[judgement]` Ratify `ε_rel` against that reading. Proposal §6's
    **provisional `1e-8` relative is NOT adopted** — it is a starting point
    with a stated derivation, and the measurement decides.
  - `[judgement]` Set the curvature-to-noise ratio by **calibrating it to
    reproduce the STEP-STABILITY verdict on the slice 7c fixture — "2 of 7
    directions carry no resolvable curvature", i.e. 5 of 7 identified** — which
    read identically across all four readings (ADR-219 amendments 2-4). NOT
    from `ε_f`: the first-principles floor lands near machine epsilon and would
    call almost everything identified.
    **Do NOT calibrate against the eigenvalue-SIGN count.** *"5 identified
    directions of 7"* was **RETRACTED** by ADR-219 amendment 2 — it read
    `5 / 7 / 6 / 5` across four readings of the same fixture. The step-stability
    verdict is a different quantity with the same digits (amendment 3's warning
    box). `identified_direction_count` makes `floor` **required** so a sign
    count cannot be obtained by accident; choosing `floor` to make the sign
    count read 5 would defeat that guard on purpose. (An earlier draft of this
    criterion asked for precisely that — caught in PR #234 review.)
- **SLICE 8 MUST RE-RUN THE LADDER SLICE 7 FAR-`phi` READING (added 2026-10-01,
  ADR-236 / `PLAN_mgcv_capability_ladder.md` slice 7b).** Ladder slice 7 found
  `mgcv` reaching a lower-scoring stationary point than `fit_polaris_gam` on
  `quasipoisson` fixed `scale=6` (`eta` diff `0.284`, `edf_total` diff `-2.18`,
  tier 3; `mgcv`'s point `204.2549` vs Polaris's `205.0760` under Polaris's own
  criterion). It is an optimiser/landscape finding, so this slice is where it
  can close.
  - `[machine]` After the new solver lands, run
    `scripts/gam_quasipoisson_fixed_scale_probe.R` through the
    `mgcv-conformance.yml` step "Compare the quasipoisson(log) fixed-scale fits"
    at tier 3 and record the phi=6 row (`agrees`, and the score at each side's
    point) in this slice's ADR. A solver that is "reliable" but still lands at
    `205.0760` has not met this slice's own purpose (ADR-224: reliable
    convergence and convergence to `mgcv`'s basin are different properties).
  - **If this slice closes the phi=6 gap, its PR must also make that CI step
    required** (maintainer decision 2026-10-01, ladder slice 7b "option C"):
    blocking, gated on `eta`/`edf_total` only, never `log10(sp)`.
  - The CI step is a non-gating annotation (`continue-on-error`), and the path
    filter on `gam_reml_optimize*.py` / `gam_reml_gradient.py` re-runs it
    automatically, but nothing fails if it still disagrees — hence this
    explicit task rather than reliance on the step.
- **Status: PROMOTED 2026-10-03 to its own active epic, `docs/PLAN_wood_outer_solver.md` (ADR-241), which carries this scope and DoD in full.** Originally REGISTERED, not started. Raised by the maintainer, 2026-09-05:
  *"we need a reliable solver (mgcv achieves this so a real and implementable
  mechanism exists, we might want to understand better how we might emulate
  this with python)."*

**Why, in one measurement.** `mgcv` on this epic's own fixture is
**bit-identical** across `OPENBLAS_NUM_THREADS` of 1, 2 and 4 and across repeat
runs — `0.000000e+00` on `log10(sp)`, `eta` and `edf_total` alike. Our
`multistart(9)` on the same fixture moves `edf_total` by `9.94` and the REML
score by `34.34` between 1 and 4 threads, intermittently (2 of 4 seeds).
Neither of our configurations passes both reproducibility axes (ADR-222
amendment 1). The target is demonstrably achievable; we do not achieve it.

**RE-SCOPED by ADR-222 amendment 2, which closed the mechanism.** The
justification is NOT "the determinants are corrupted" — measured, they are not:
`Δ log|X'WX+S|` and `Δ log|S|+` are both `0.000e+00` across thread counts, and
the whole score spread is `beta' S beta` (the accounting closes to 100%). Slice
7h fixes that term's REPRODUCIBILITY cheaply. What remains for this slice is
narrower and still real:

- **(a) ACCURACY.** `beta' S beta` is wrong in the fifth decimal against
  `float128` (`6.8e-05` at spread 11) because forming `S beta` cancels ten
  digits — and slice 7h does NOT improve that (it is slightly less accurate).
  Section 3.1's reparameterisation is what makes the criterion *right* at these
  spreads, as opposed to merely *stable*.
- **(b) DETERMINISM.** Even with a stable criterion, random starts and
  best-of-N selection remain sources of environment-dependent nondeterminism.
  A deterministic Newton solver removes them by construction.

**What Wood (2011) Section 3 actually prescribes**, per outer trial `rho`:
(1) reparameterize so large-norm `lambda_j S_j` terms cannot act outside their
range spaces; (2) Newton-based PIRLS for `beta_hat`; (3) first AND second
derivatives of `beta_hat` w.r.t. `rho` by implicit differentiation; (4) evaluate
criterion and derivatives — then a Newton step **with step-length control and
the Hessian perturbed to positive definite if it is not**. `mgcv` ships exactly
this (`optimizer = c("outer","newton")`, `mgcv.half`, `irls.reg`) and **has no
random multistart at all**.

**Scope.**

- The **analytic Hessian** of the REML score w.r.t. `rho` (Wood Section 3.5 and
  Appendix; the gradient already exists, ADR-220). Derive from the paper, do not
  transcribe from `mgcv` — same licensing and verification footing as slice 7d.
- **Newton with the two safeguards**: step-length control, and
  positive-definite perturbation of the Hessian.
- **Wood Section 3.1's reparameterisation carried through the fit and the
  derivatives**, not only through `log|S|+`. `gam_reml_appendix_b` already
  builds the accumulated orthogonal transform and the stable square root `E`,
  both tested on their own terms and wired to nothing — this is what they were
  built for.
- **A deterministic, principled starting point**, and **retiring random
  multistart** from the reliability story (it may stay as a diagnostic).

**Registered prediction.** Reproducibility on BOTH axes follows by
construction: with no random component and a well-conditioned computation, the
cross-seed axis becomes vacuous and the cross-thread axis collapses to
floating-point noise well inside any meaningful tolerance. **If the thread axis
does NOT collapse once Section 3.1 is carried through**, the cause is not
conditioning and ADR-222 amendment 1's second candidate — the discontinuity of
best-of-N selection — becomes the live hypothesis instead.

**Sequencing note.** ADR-222 amendment 1's registered hypothesis (that the
missing Section 3.1 reparameterisation is what breaks the thread axis) is
testable on its own, cheaply, BEFORE this slice is built: apply the existing
transform and re-run the thread axis. **Do that first.** It either motivates the
full slice or redirects it, and it costs a fraction of building the Hessian.

**Definition of Done, tagged per ADR-209 decision 3.**

- `[machine]` Both reproducibility axes re-measured on the same fixture and the
  same protocol as ADR-222 amendment 1, reported beside its readings.
- `[machine]` The analytic Hessian verified against a central difference of the
  analytic GRADIENT on all three link/family combinations, before composition —
  the same discipline slice 7d used one order below.
- `[machine]` `SELECT_FREE_SP_MODEL_CLAIM` re-measured, tier 1 AND tier 3, with
  the provenance unchanged (INDEPENDENT) and the reading stated under both the
  old and new solver.
- `[machine]` `tests/qa/golden_outputs/` byte-identical.
- `[judgement]` The claim about reproducibility names the axes, the tolerance
  and the structure measured — and does not become an unqualified "reliable".

**Out of scope.** Re-pointing production at the new solver (Anchor 7 — a
separate maintainer decision); `bam`/`discrete=TRUE`; and the convergence FLAG
itself, which ADR-222 amendment 1 records as not implementable until a
configuration passes both axes.

### Deferred to a later epic: `bam` + `discrete = TRUE` + fREML

`bam(discrete = TRUE)` is a different algorithm, not a faster `gam` — discretised
covariates and the Wood/Li/Shaddick/Augustin method. Two measurements bound the decision:
at fixed `sp` on a `paraPen`-only model, `bam` agrees with `gam` to **2.1e-12**, so nothing
in slices 1-7 is invalidated by deferring it; and `bam` at 125,000 rows takes **1.69 s**,
so performance is not the reason to want it. Maintainer decision, 2026-08-10.

### Slice 9: rank-deficient designs — pivot the unidentified coefficient out, as `mgcv` does

> **STATUS: DONE 2026-10-09 (ADR-255, `feat(mgcv-parity)`, INDEPENDENT, tier 3 run 37977750939).** Exit criterion met for `eta`, `edf_total` and the `Vp`-based `se`; **two measured limitations**: the unconditional `Vc` of a pivoted fit is refused (not pivot-invariant) and per-term edf is pivot-dependent (summary comparison: one of two rank-deficient cells misses by 1.002). Both are INTERIM: the maintainer (2026-10-10) did not accept them and registered Slice 10 below.

**Registered 2026-10-07 (maintainer: a use case for `s(x) + s(x, by=f)` exists; ADR-250).** Mechanism class **(ii)** criterion / rank handling — NOT the outer search.

**The defect (measured, ADR-250).** A smooth and a factor-`by` smooth of the same covariate share their linear null space, so `rank(X) < p` and `X'WX + S` has an exactly null direction (probe draw: `rank(X)` 22 of 29, min eigenvalue 7e-15). `mgcv` pivots the unidentified coefficient out of the criterion, the edf and `Vp`; this engine does not, so `log|X'WX+S|` runs through rounding noise. Until this lands, `vcov` / `se_fit` REFUSE such a fit and P3 refuses the construct.

**Design (the cheapest that keeps every downstream consumer unchanged).** At design-assembly time find the directions `v` with `S_total v = 0` and `X v = 0` (SVD of `X` restricted to the penalty null space), and eliminate one coefficient per direction by pivot (a fixed-zero column). `v` is in the null space of every penalty, so the penalties restricted to the kept columns are unchanged; the fitted function space, `eta`, edf and `log|S|_+` are unchanged; only `log|X'WX+S|` becomes the identifiable-subspace determinant `mgcv` uses. Record the dropped columns in `ModelDesign` / `TermState` so `predict_design` applies the same elimination, and the criterion, gradient, Hessian, `vcov` and `predict` need no change. Eliminating by pivot is valid for structurally rank-deficient designs (W-independent for positive weights); a weight-dependent rank loss (zero weights) is out of scope and stays refused.

**Pre-registered evidence (tier 1, hypothesis, 2026-10-07 — NOT committable).** An uncommitted experiment dropped the single pivot column on the probe's `gaussian_factor_by` draw and refit under Newton: converged in 11 fits, `edf` diff +0.0037 (was -1.54 tier 1 / +0.458 tier 3), `eta` at training rows 8.4e-5 (was 3.2e-2), `log10(sp)` within 0.015 on three blocks and 0.14 on the plateau block. This supports the mechanism and puts the cost at one slice; the tier-3 reading is the slice's job.

**Scope.** (1) rank detection + pivot elimination in `assemble_model_design`, stored in `ModelDesign`/`TermState`; (2) `predict_design` applies it; (3) lift the `vcov` refusal for pivoted designs (the pivoted-out coefficient has zero variance, as in `mgcv`); (4) INDEPENDENT tier-3 comparison on `gaussian_factor_by` and one more rank-deficient structure (e.g. `s(x) + s(x, by=f) + f`), under ADR-221's gate and ADR-250's `se` gate; (5) P3's structural refusal (`rank(X) < p`) becomes "accepted when pivotable".

**Effort estimate: one slice, one session**, riskiest part being conditioning of the SVD-based detection (threshold derived, not tuned; the same `p * eps * max` rule as the covariance guard) and whether `mgcv`'s pivot choice changes any quantity compared (it should not: `eta`, edf, `se` are pivot-invariant; `sp` and coefficients are not compared).

**Release condition.** After preview slice P3 (the refusal it relaxes), BEFORE P5 states the factor-`by` limitation's size; or earlier on preview-user demand. It is not a solver slice and does not touch Slice 3b. **Exit criterion.** `gaussian_factor_by` meets ADR-221 (`eta` < 2e-2, `|edf|` < 1) and ADR-250's `se` gate at tier 3, on a fit that converges.

### Slice 10: reproduce `mgcv`'s choice of the unidentified coefficient

**Registered 2026-10-10 (maintainer decision on PR #263, Q10).** Mechanism class **(ii)**. Supersedes the "accepted limitation" reading of ADR-255 Decisions 3 and 4, which are interim until this lands.

**Why.** If `mgcv` drops the same coefficient every time for a given model and data, its choice is a rule, not arbitrary; users will compare `summary()` per-term edf and `predict(..., unconditional=TRUE)` with R.

**The condition: "consistent" must be shown, not assumed.** Slice 9 found the choice among exactly tied candidates can be decided by rounding noise; `mgcv` uses LAPACK pivoted QR and could have the same exposure. If `mgcv`'s choice is itself noise on tied candidates there is no rule to copy and today's refusal / report-only state stands.

**Steps (one session, more if step 2 shows real work):**
1. **Find the mechanism in `mgcv`'s source and name it in the ADR** (function and lines, not inferred from outputs). Candidates: `gam.side()` / `fixDependence()` (identifiability side conditions for terms sharing a covariate, which delete columns from the higher-order term at setup); the rank-deficient pivoting inside `gam.fit3` / `Sl.fitChol` after reparameterisation. Settle which coefficient basis the drop happens in (`last.para - first.para + 1` still counts the redundant coefficient).
2. **Stability check of the oracle, before any Polaris code.** On the pinned image, identify which coefficient `mgcv` eliminated on `gaussian_factor_by_with_bare_smooth` and `gaussian_factor_by_bare_smooth_and_main`; check it is identical across two `OPENBLAS_NUM_THREADS` settings and a re-ordering of factor levels or a second data draw. Record in the ledger either way; if not stable, stop and report.
3. **Implement the rule** in `gam_rank_pivot.choose_pivot_columns` (or upstream if the mechanism is `gam.side`), derived from the source — never by trying columns until the numbers match.
4. **Lift the `Vc` refusal** and restore per-term edf as a gated summary column for pivoted fits.

**STATUS 2026-10-10: DONE AS A FINDING (ADR-256, `harness(mgcv-parity)`); steps 3-4 NOT built, by this slice's own condition.** Step 1: the mechanism is `gdiPK` in `src/gdi.c` (pivoted QR `dgeqp3` of the balanced `[R1; Es]` in the sp-dependent reparameterised basis), not `gam.side`. Step 2 (tier 3, run 38014547575, `sha256:0d54c192…`): the candidates are exactly tied (5-way, spread <= 2.4e-15) and `mgcv`'s own eliminated coefficient differs between `OPENBLAS_NUM_THREADS` 1 and 4 in 15 of 24 draws; its per-term edf then moves by exactly 1.000 and its `Vc` `se` by up to 3.9e-02, while `edf_total` and `Vp` `se` do not move. There is no rule to copy. Acceptance below is therefore NOT MET and cannot be met against this oracle; the maintainer's question is whether to stop gating per-term edf for pivoted fits (CONTINUATION Q13).

**Acceptance (INDEPENDENT, tier 3, existing gates, none widened):** per-term edf within ADR-253's gate and `Vc` `se` within ADR-250's 2e-2 on both existing rank-deficient cells, **plus one new rank-deficient structure not used while developing the rule** (e.g. three smooths of one covariate, or a two-factor `by`); `eta` / `edf_total` / `Vp` stay where Slice 9 left them. **Release condition.** Next parity session after PR #263 merges.

## 4. What is explicitly out of scope

- **Replacing `mgcv` in the exploration workflow** (§1).
- **`gamboost` / componentwise boosting** (§1). `mboost` is in the image for comparison.
- **`bs = "fs"`** — superseded by `sz` in the selected form; recorded in §7.
- **Deleting or re-pointing the existing engine** (Anchor 7).
- **Re-deriving the committed findings.** This epic compares; it does not overwrite
  `MEASUREMENT_experience_gam_*.md`.

## 5. Risks, in the order they are likely to bite

1. **`mgcv`'s internal reparameterisation may make Stage A ill-posed as stated.** If
   `lpmatrix` is post-constraint and `smoothCon()` pre-constraint, then "our `X` equals
   `mgcv`'s" needs a chosen referent. Slice 1 resolves it; if neither referent works, the
   fallback is to compare the **column space** and the fitted values rather than the matrix,
   which is weaker and must be recorded as such.
2. **`sz` is under-documented relative to `cr` and `te`.** Reading the constraint
   construction out of `mgcv`'s source may be necessary. Budget real time; Stage A makes it
   safe to get wrong repeatedly.
3. **The 21-dimensional optimiser may be badly conditioned** where the 2-D grid was merely
   shallow. ADR-187 amendment 2 measured 3.85 REML units across 5.5 decades for a 2.6x edf
   change; in 21 dimensions that flatness is a convergence problem, not a curiosity.
4. **The Kass-Steffey covariance is already known wrong** (ADR-189 amendment 1: ours
   inflates 1.11-1.21x where `mgcv` inflates 1.49-1.87x). Whatever this engine reports as a
   band inherits that defect until it is fixed. It is tracked as a BLOCKER against the old
   epic's arithmetic, and it is **not** re-solved here by assumption.

## 6. Predictions, registered before slice 1 is written

The discipline that has now paid off three epics running: write the interpretation table
before the measurement, including the rows nobody wants.

| Prediction | If it holds | If it fails |
|---|---|---|
| **Stage A on `cr` agrees exactly once knots match, and any disagreement is knot placement rather than the spline recursion** | The basis work is a transcription job with a tight oracle, and the remaining risk is all in `sz` and the optimiser | The recursion or the penalty derivation differs, and slice 2 is materially larger than planned |
| **`sz` is the hardest of the three bases** | Budgeting most of the basis time there was right | Whichever is harder tells us where `mgcv`'s machinery actually lives, which is worth knowing |
| **The optimiser does not land on `mgcv`'s `sp`, but `edf` agrees far better than `sp` does** | Confirms `edf` as the quantity to gate on and `sp` as a diagnostic — the same lesson the old epic's level 2 taught at two dimensions | If `sp` agrees tightly, the criterion is better identified than expected and the tolerances can tighten |
| **The MI contrast agrees better than `η` does** | Anchor 2's ordering is right: the contrast cancels the intercept and anything constant in year | Something term-specific is wrong in the year direction, and the contrast is the diagnostic that found it |

**A slice that refutes one of these is a successful slice.** Anchor 9, and the old epic's
record: its registered hypothesis came back false in slice 3 and was trustworthy for
exactly that reason.

## 7. Context for the next session

- **Read Anchor 1 and Anchor 2 before writing code.** They are the two that change what
  you build, not just how you check it.
- **The local oracle is a SCRATCH oracle.** `apt-get install -y r-base-core r-cran-mgcv
  r-cran-jsonlite`, ~3.5 min. It gives **mgcv 1.9.1 / R 4.3.3 on reference `libblas`** —
  where the image is **1.9.4 / 4.6.1 on OpenBLAS**. Different release *and* different BLAS,
  so it cannot reproduce the image's last bits at Anchor-1 precision. Iterate locally,
  verify on CI (~1 min per dispatch); only a CI number may be committed.
- **The oracle image now carries `mboost` 2.9.13**, at digest
  `sha256:8853bf2b600f6ce0fcae8e29d0a78e4b95ed3603dacb4f5cafa49e7c29606b7c` — upstream
  build 2. **The predecessor, build 1
  (`sha256:a77a61cf231933e17ec037ee0a63450067f66200a29ebc1cddbed14b8625ce8e`), is the
  build that produced ADR-189 amendment 1's numbers**, and it still resolves.
  **And the maintainer recorded a finding worth keeping:** the `r4.6.1-2026-08-01` tag was
  moved onto the new image, so that tag no longer identified a unique build — anyone pinning
  it silently picked up `mboost`. Nothing broke, and it is a live demonstration of why the
  workflow pins by digest on a tag that *looks* like it encodes everything relevant.
  **Fixed upstream in R-Gam-base PR #3:** immutable never-reused tags
  (`r<R>-cran<snapshot>-b<NN>`), a digest-keyed `BUILDS.md` catalog, and a CI refusal to
  push an existing tag. `r4.6.1-2026-08-01` is deprecated rather than deleted, because GHCR
  deletes package *versions* and that tag sits on a digest this repo pins.
- **`select = TRUE` is why `gamboost` is not a parity target.** It shrinks terms to exactly
  zero inside penalized likelihood: edf 47.36 → 16.96 on synthetic data of the target shape.
- **The MI term is a varying-coefficient term, not a tensor**, and it is better conditioned
  than what the old epic built. Do not "improve" it into a `te()`.
- **`weights` are not an `offset`.** Anchor 5. The target uses weights and no offset; the
  existing polaris engine uses an offset. Both are wanted.
- **`bs = "fs"` was in an earlier maintainer formula and is superseded by `sz`.** If a later
  epic wants it: 2-3 penalties per term, versus `sz`'s constraint-based construction.
- **Do not compare coefficients outside Stage A** (Anchor 2). It is the mistake that looks
  most like rigour and is least informative.

## 8. Disposition of `PLAN_penalized_mi_surface.md`

Slices 1-5 of that epic are **done and merged**; `tr(F)` is verified and the Kass-Steffey
covariance is refuted. Slices 6-7 are **PARKED, not abandoned**, on maintainer direction:

- **Slice 6 (harness integration)** would surface `--penalized`, `edf` and a band for a
  two-margin P-spline tensor that this epic supersedes. Throwaway work.
- **Slice 7 (real data against the registered predictions)** would run that same superseded
  model on real experience.

**The level-4 Kass-Steffey under-inflation is NOT parked.** It is covariance arithmetic,
engine-agnostic, small, and it closes the standing bar on labelling any interval a 95%
band. It stays a BLOCKER against the old epic and should be taken before or alongside slice
1 here.

The old CONTINUATION's refinement backlog must be harvested into the latest
PRODUCT_DIRECTION **before** its status changes — the routine's rule, and the reason
~25 items were once invisible the day their feature shipped.
