# Routine: mgcv Parity (convergence loop against a live oracle)

> **2026-12-26 (ADR-269): the engine this routine was written for is no longer in this repository.** It is
> the [`hgam`](https://github.com/jonathancrawford05/hgam) package, and work on it or on its comparison
> with `mgcv` belongs there, under that repository's own routines. **A run that arrives here with parity
> work as its task has none to do in this repository: say so and stop.** What still applies here: the
> delivery and provenance rules, for slices of `PLAN_gam_dashboard_stabilise_retire.md`. The
> `mgcv-conformance` workflow and its scripts were deleted on 2026-12-28 with the penalized model they
> covered (ADR-271), so skip every step below that runs them.

**Trigger:** scheduled, daily — or on demand.

> **THIS FILE IS THE INSTRUCTION SET; THE REGISTERED PROMPT POINTS AT IT.** The
> scheduled task's own text says so — *"Read `docs/ROUTINE_MGCV_PARITY.md` IN FULL
> before writing any code, then follow it exactly — it is the authoritative
> instruction set for this routine and it supersedes anything in this box that
> conflicts with it."* **So an edit here takes effect on merge. No re-registration.**
>
> **But the box also restates parts of this file in shorter form** — DELIVER in
> particular. A shorter restatement does not *conflict* with the fuller version here,
> so the supersede clause is not what protects you; *"follow it exactly"* is. **If you
> read the box's DELIVER, read this one too and take the union.** The box has already
> gone stale once this way: its CURRENT STATE section asserted things that were false
> for eight days before anyone noticed. If you find the two disagreeing on fact rather
> than length, **this file wins** — and say so in the session log, because trimming
> the box is a maintainer edit nobody else can make.
**Repo:** `jonathancrawford05/polaris-re`
**Connectors:** GitHub
**Plan:** `docs/PLAN_gam_dashboard.md` (the ACTIVE epic from 2026-10-21); previous: `docs/PLAN_gam_real_data_readiness.md` (R1-R4, merged; ADR-257; previous: `docs/PLAN_gam_parity_preview.md`, DONE);
parent plan and anchors: `docs/PLAN_mgcv_parity_engine.md`
**Created:** 2026-08-10, from maintainer direction plus the measurements in the parent PLAN §1.

> **ACTIVE EPIC POINTER (maintainer, 2026-11-08, ADR-264 ACCEPTED) — READ THIS FIRST.** The active epic is **`docs/PLAN_gam_dashboard_stabilise_retire.md`** (stabilise the HGAM in the dashboard, then re-wire and deprecate the older experience-GAM; slices S1-S3, R1-R3; its CONTINUATION is `docs/CONTINUATION_gam_dashboard.md`). D2 is merged (PR #279); **D3 is parked**. ADR-264 and the plan were CONFIRMED by the maintainer on 2026-11-08 (PR #282), S1 was IMPLEMENTED 2026-11-09 (ADR-265, awaiting merge): S1 merged (PR #283); **S2 DONE 2026-11-09 as a finding (ADR-266: slogdet warnings not reproduced on synthetic data; maintainer locator run pending)**; S3 IMPLEMENTED 2026-11-10 (ADR-267, awaiting merge; its pre-registered sharp-truth property FAILED, a result); the next session takes R1 (docs only) unless the maintainer answers the S3 questions first. The 2026-10-21 pointer below is kept as the record.
>
> *Previous pointer follows.*

> **ACTIVE EPIC POINTER (maintainer, 2026-10-21, after PR #275) — superseded 2026-11-08.**
> The active epic is now **`docs/PLAN_gam_dashboard.md`** (the HGAM fitter in the existing dashboard page, read-only first; slices D1-D3). **Epic started 2026-10-22 (ADR-262, `docs/CONTINUATION_gam_dashboard.md`); D1 is IMPLEMENTED and awaits merge. The next session takes D2 only if its release condition (the maintainer's written go) is met; otherwise it reports waiting.** Its decisions (§3) are the maintainer's and are not re-asked. The previous epic `docs/PLAN_gam_real_data_readiness.md` (R1-R4) is merged with no open slice; its pick-up notes (`ti()` with `tp`; `select=TRUE` with `tp` beside a factor-`by`, owned by the outer-solver plan) stay in its CONTINUATION. This epic is not a parity epic: the SETUP/provenance steps below still bind any comparison it reports, and a number Polaris computes alone is labelled MEASUREMENT.
>
> *Previous pointer (2026-10-10, ADR-257) follows.*

> **ACTIVE EPIC POINTER (maintainer, 2026-10-10, ADR-257) — superseded 2026-10-21, kept as the record.**
> The active epic is **`docs/PLAN_gam_real_data_readiness.md`** (`docs/CONTINUATION_gam_real_data_readiness.md`;
> **R1 DONE 2026-10-11, ADR-258, PR #266; R2's routine half DONE 2026-10-11 (ADR-259); **R2 DONE 2026-10-15** with the maintainer's run recorded. The ceiling was exceeded, so R3 (`bam`, R3-bam) ran next (ADR-260); **R3 DONE 2026-10-20** (maintainer, ADR-260 amendment 23; the `S1_mid` (B) miss is a recorded limitation), **R4 (`tp`) IMPLEMENTED 2026-10-21 (ADR-261, awaiting merge/maintainer DONE) — all four slices exist, so the next session should ask the maintainer what follows**; maintainer order 2026-10-15**; the `select=TRUE` solver findings are in
> `docs/FINDINGS_select_factor_by_outer_search.md`). Its slices are R1 `select=TRUE` + factor-`by`, R2 the ILEC trial and profile,
> R3 scale (gated on R2's measurement), R4 `tp`; **execution order R1, R2, R3 (revised 2026-10-15: needed, runs next), R4; originally R1, R2, R4, then R3 only if the
> 10-minute ceiling is exceeded or the Polaris/`mgcv::gam` wall-time ratio is above 1.5** (maintainer, 2026-10-10). **Parity-engine Slice 10 is DONE as a finding
> (2026-10-10, ADR-256: `mgcv`'s choice of eliminated coefficient is rounding noise on exactly tied
> candidates, so there is no rule to reproduce; its steps 3-4 were not built); `PLAN_mgcv_parity_engine.md`
> has no unchecked slice.** **"The PLAN's next unchecked slice" in this file
> means that plan's next slice.** Read its §2 (definition of done), §3 (the **maintainer-run step
> protocol** and the derived-scalars-only contract: the routine never has the ILEC data, and a
> real-data slice ends the cloud session as WAITING ON MAINTAINER RUN) and §5 (the rules that keep it
> from spiralling) before anything else; they bind this routine as firmly as the nevers below.
> Tier L ("pinned digest run locally by the maintainer", ADR-257 decision 2) is a labelled
> evidence tier for real-data runs only.
>
> *Previous pointer (2026-10-06, ADR-248): `docs/PLAN_gam_parity_preview.md` — DONE (P1-P5,
> ADR-249..254); parity-engine Slice 9 DONE (ADR-255) and Slice 10 DONE as a finding (ADR-256:
> `mgcv`'s choice of eliminated coefficient is rounding noise on tied candidates, so there is no
> rule to reproduce). The capability ladder (6b, L6-L11) waits behind the new epic, except L7 `tp`,
> which is R4.*
>
> *Previous pointer (2026-10-03, ADR-241): `docs/PLAN_wood_outer_solver.md` —
> DONE 2026-10-06 (ADR-248). Its §1-§2 still record why eleven slices circled
> the outer search, and the rule below ("MECHANISM BEFORE SLICE") still applies:
> a gap whose mechanism is the outer search is a limitation to record (preview
> §4 rule 3) or Slice 3b's release condition — never a new start strategy.*

> **SLICE 4 CLOSURE RULE (maintainer, 2026-10-05) — EXECUTED 2026-10-06 (ADR-248);
> kept as the record of how the epic closed. Items 1-5 are done; item 5's
> sequencing is now the pointer above.**
> Slice 4 has been split into 4a, 4b and 4c part 1, and the same three items
> have been carried, "not run this session", through every part. That is the
> pattern ADR-241 was written to stop. So:
>
> 1. **The remainder of Slice 4 is ONE session and ONE PR, with no further
>    split.** Its scope is exactly:
>    (a) re-measure the restricted projected-gradient plateau on the post-7h
>        criterion (`PROPOSAL_convergence_certificate.md` §6, item 2) and **put
>        the `ε_rel` / curvature-to-noise question to the maintainer in that
>        PR's body and in the CONTINUATION under "Maintainer questions", with a
>        recommended value**. Do not wait for the answer;
>    (b) the INDEPENDENT `log10(sp)` reading vs `mgcv` on `select=TRUE` N=7,
>        reported under ADR-221 (which does not gate `log10(sp)`), per block;
>    (c) **flip `fit_polaris_gam`'s default to `outer="newton"`**. Multistart,
>        the two-start rule, `initial_sp_start` and `outer="lbfgsb"` remain as
>        opt-in diagnostics. A test that pins L-BFGS-B behaviour gets
>        `outer="lbfgsb"` passed explicitly — that kwarg addition is
>        pre-approved; changing any tolerance or expected value is not;
>    (d) the `[machine]` DoD gauntlet table from one script via
>        `evidence_markdown()`, and the `[judgement]` reliability wording.
> 2. **`ε_rel` does not gate the flip.** It calibrates the convergence
>    *certificate* (reporting whether a fit is certified stationary on the
>    identified subspace); the flip rests on gauntlet cases 1-4 meeting ADR-221
>    from one start (ADR-245/246) and case 5's thread axis (ADR-247), which
>    are in hand. If the maintainer wants `ε_rel` to gate the flip after all,
>    they say so on that PR. The certificate stays the PROPOSAL's
>    own follow-up.
> 3. **Outcomes are pre-decided.** If (b) shows plateau blocks off `mgcv`'s
>    `sp` while `eta`/`edf` agree, record it as a known limitation
>    (`eta`-insensitive plateau) in the ADR and `MGCV_FEATURE_COVERAGE.md`; do
>    **not** open a solver slice. Slice 3b runs only on its registered release
>    condition. No start strategy, no tolerance change.
> 4. **If the session cannot finish (a)-(d)**, it opens the PR as WIP and the
>    next session completes the SAME scope. It does not register 4d/4e.
> 5. **When Slice 4 is DONE the outer-solver epic is DONE**, and the active
>    epic becomes **`docs/PLAN_gam_parity_preview.md`** (the next session
>    starts it: ADR + CONTINUATION). The capability ladder (6b, L6-L11) resumes
>    **after** that epic, not after Slice 4 — its order then follows what
>    preview users ask for.

---

## Why this is not the daily-dev routine

Daily-dev picks the highest-value item from a backlog and ships a slice. **This routine
does one thing: it closes a measured gap against `mgcv`, and it always knows the size of
the gap before and after.** The differences that matter:

| | daily-dev | this routine |
|---|---|---|
| work selection | ranked backlog | the PLAN's next unchecked slice; no fallback picks |
| what "done" means | a slice shipped | a **gap closed with a derivation**, or a gap **characterised with evidence** |
| first action | reproduce the item's claimed problem | **measure the current gap and write the number down** |
| iteration | implement, then test | hypothesis → change ONE thing → re-measure, in a bounded loop |
| the oracle | absent | **local for structure (2.2 s), CI for truth (~1 min)** |

The reason it can be a convergence loop at all is Anchor 6 of the PLAN: R with `mgcv`
installs in ~3.5 minutes and the conformance suite runs in seconds. **A routine that could
only guess and wait would have to be organised the way daily-dev is. This one can measure.**

**But local R is a scratch oracle, not the oracle.** It is a different `mgcv` release
against a different BLAS, so its last bits are not the pinned image's and never will be.
The authoritative measurement is a CI dispatch on the pinned digest, and the thing that
keeps this a convergence loop is that the round trip costs about a minute. See SETUP step 2
for the three tiers and which one a number may be committed from.

---

## Prompt

```
You are a senior numerical developer working on polaris-re. Your one job this session
is to move the Python GAM engine measurably closer to parity with R's `mgcv` on the
target model form, or to characterise precisely why it cannot move.

== SETUP ==

1. `uv sync --all-extras`

2. Install the LOCAL SCRATCH oracle (idempotent — check before installing):
     command -v Rscript >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
       r-base-core r-cran-mgcv r-cran-jsonlite
     export OPENBLAS_NUM_THREADS=1     # see tier 1 below; harmless if BLAS is unthreaded
   Then RECORD the versions you got:
     Rscript -e 'cat(R.version.string, as.character(packageVersion("mgcv")), "\n")'
   Expect R 4.3.3 / mgcv 1.9.1 from apt. If apt gives you a different version than last
   session, that is itself a finding: log it and do not silently attribute a moved number
   to your own change.

   == THE ORACLE HAS THREE TIERS AND ONLY ONE PRODUCES A COMMITTABLE NUMBER ==

   TIER 1 — LOCAL apt R. Free, ~2.2 s per conformance run. R 4.3.3 / mgcv 1.9.1.
     USE IT FOR: does this call exist, what shape does it return, does mgcv error on this
     spec, what are the knots called, is my hypothesis even coherent. Structure, not values.
     NEVER FOR A COMMITTED NUMBER, and the gap is bigger than the version string suggests:
       - mgcv 1.9.1 is THREE releases behind the image's 1.9.4. Both satisfy `bs="sz"`'s
         >= 1.9-0 requirement, so the feature is present in both — but the numerics are not
         guaranteed equal, and SLICE 6 IS EXACTLY WHERE THAT WOULD BITE.
       - Different BLAS entirely. Local links reference `libblas`; the image links OpenBLAS.
         Two BLAS implementations do not agree in the last bits on any nontrivial reduction,
         so local output CANNOT be expected to match the image at Stage-A precision (~1e-15)
         no matter how correct your code is. A local-vs-image difference at that scale is
         evidence of nothing.

   TIER 2 — THE PINNED IMAGE, RUN LOCALLY. Currently UNAVAILABLE: this environment has the
     `docker` binary but NO DAEMON (verified 2026-08-11). If a future environment has one,
     the invocation contract is enforced upstream and this is the exact command:
       docker run --rm -v "$PWD:/work" -w /work "$ORACLE_IMAGE" \
         Rscript scripts/mgcv_conformance.R data/mgcv_exchange/synthetic out.json
     Check once with `docker info`; if it fails, you are on tiers 1 and 3 and that is fine.

   TIER 3 — CI ON THE PINNED DIGEST. THE ONLY AUTHORITATIVE MEASUREMENT, and fast enough to
     sit in the inner loop: push the branch, then dispatch and read the result.
       - trigger: GitHub MCP `actions_run_trigger` / `run_workflow`, workflow
         `mgcv-conformance.yml`, ref = your branch (it has `workflow_dispatch:`)
       - read: `actions_list` / `list_workflow_runs`, then the job summary for
         `r_version`, `mgcv_version`, `exchange_sha256` and the per-level verdicts
       - MEASURED COST: ~1 minute end to end (run 31520420241: 17:59:50 to 18:00:37).
     A CI round trip per verified hypothesis is affordable. Budget for it rather than
     talking yourself into committing a tier-1 number.

   IF TIER 3 CANNOT MEASURE YOUR QUANTITY, ADD A PROBE — DO NOT FALL BACK TO TIER 1.
     The conformance suite computes what it computes. When a hypothesis needs something it
     does not — `mgcv`'s outer Hessian, its coefficients at perturbed `sp`, any internal
     intermediate — write a small R script, run it inside `$ORACLE_IMAGE` as a DIAGNOSTIC
     step (asserting nothing, gating nothing), and read the result from the job summary.
     `scripts/ks_formula_probe.R` and its step in `mgcv-conformance.yml` are the worked
     example: ~40 lines and one step.

     REACHING THIS POINT IS NOT A LICENCE TO COMMIT A TIER-1 NUMBER. It is the moment the
     probe gets written. This rule exists because the dead end is what actually causes the
     violation: ADR-190 was first published from tier 1 not because CI was slow but because
     the suite did not compute the quantity and nothing here said what to do about it, so
     the session argued its way around the rule instead. PR #195's review caught it. The
     re-measure took forty lines.

   THE RULE THAT FALLS OUT: iterate on tier 1, VERIFY ON TIER 3, and record which one
   produced every number you write down. A tier-1 number in the ledger is a hypothesis; a
   tier-3 number is a result. Concretely, where each may appear:
     - TIER 1 may appear in `docs/CONFORMANCE_LEDGER.md` and the session log, LABELLED,
       as a hypothesis or a provisional reading.
     - TIER 3 ONLY in `docs/DECISIONS.md` and `PRODUCT_DIRECTION`. Those are permanent
       claims that later work is built on, and a number that enters them is treated as
       settled by everyone downstream.
     - TIER 3 ONLY, likewise, in SOURCE DOCSTRINGS, `CONTINUATION_*.md` and `PLAN_*.md`.
       The two lines above read as a complete partition and are not one (PR #195 review
       [P2]): ADR-190's figures also live in `smoothing_uncertainty`'s docstring and in
       both CONTINUATIONs. The dividing line is not the file type, it is WHO READS IT AS
       SETTLED — a docstring is quoted back at people more often than an ADR is, and a
       CONTINUATION is the first thing the next session believes.
     - THE GENERAL RULE, so you do not have to find your file in a list: if a number is
       going somewhere a future reader will treat as established fact, it is tier 3. If it
       is going somewhere that records what this session tried, tier 1 is fine and must be
       labelled.

   AND WHY NOT A MAGNITUDE CARVE-OUT, since it will occur to you as it occurred to ADR-190.
     The argument is "this finding is a factor of 3-4 against a 0.25 tolerance, so last-bit
     noise cannot touch it". That is sound against ONE of the two things tier 1 differs by.
     Local R differs from the image in BLAS (bounded, ~1e-15 relative — magnitude does
     protect you) AND in `mgcv` VERSION (1.9.1 vs 1.9.4, three releases — knot placement, a
     default, a reparameterisation can change, and the effect is UNBOUNDED). No size of
     finding is safe from a version change, because a version change is not noise, it is
     different code. ADR-190's tier-1 and tier-3 ratios did agree to every digit — which
     establishes that those quantities did not move between 1.9.1 and 1.9.4, not that
     magnitude predicts safety in general. Maintainer decision, 2026-08-15: **no carve-out.**

3. Read in full before writing code:
   - `docs/PLAN_mgcv_parity_engine.md` — especially Anchors 1, 2 and 8
   - `docs/CONTINUATION_mgcv_parity_engine.md` (if it exists)
   - `docs/CONFORMANCE_LEDGER.md` (if it exists) — what has already been tried
   - `docs/VERIFICATION_STANDARD.md` — **read this before writing any comparison.** It
     defines what makes a comparison parity evidence rather than a harness check, and
     §5 states exactly what this epic has and has not proven today.
   - CLAUDE.md, and `docs/DECISIONS.md` for ADR-189 + amendments 1 and 2, ADR-190, and
     **ADR-191/192/193** (Stage A's referent, the index-range convention, and the
     provenance rule).
     READ ADR-190 BEFORE ADR-189 AMENDMENT 1's level-4 section: amendment 1 names three
     suspects for the Kass-Steffey under-inflation and ADR-190 refutes all three by
     measurement. The gap is in the FORMULA, not our arithmetic, and two tests now pin
     that arithmetic as correct. Do not go bug-hunting in `smoothing_uncertainty`.
   - `docs/RUNBOOK_mgcv_conformance.md`

4. `make test` — TOLERANCE-AWARE baseline, exactly as daily-dev does it. Record the
   failure set, compare against the previous session log's stated baseline, PROCEED on a
   match, STOP on a new or changed failure. Do not deadlock on known-standing failures.

   ONE THING THIS ROUTINE'S OWN SETUP CHANGES, so do not misread it as a code change:
   installing R in step 2 flips `test_the_r_script_runs_end_to_end_and_agrees` from
   SKIPPED to PASSED — it is gated on `rscript_mgcv_available()`. So a parity run sees
   **one more pass and one fewer skip** than a run without R, on identical code.

   THE DELTA IS THE DURABLE PART; the absolute counts move every time a test lands, so
   treat the numbers below as a dated observation rather than a target:
     - 2026-08-11, `main` @ `95c3f46`: 3174 / 4 skipped without R, 3175 / 3 with it
     - 2026-08-15, `main` @ `5a3d51a`: 3175 / 3 with R
     - PR #195 adds 3 tests, so once merged expect **3178 / 3 with R** (3177 / 4 without)

   Compare against the last PARITY session's baseline, and if you are diffing against a log
   written by a non-R routine, account for that one test before calling anything a
   regression. If the count differs from the last parity log by exactly the number of tests
   the intervening merges added, that is not a regression — check `git log` before stopping.

== MEASURE FIRST ==

5. BEFORE CHANGING ANYTHING, run the conformance state and write the gap down.

   This is the routine's version of daily-dev's VERIFY PREMISE, and it is stricter: you
   are not checking whether a bug report is true, you are establishing the number this
   session will be judged against. A session that cannot state its starting gap cannot
   claim to have closed one.

   Record, in the session log:
   - every Stage-A metric per term (design and each penalty block)
   - the Stage-B metrics at fixed `sp`
   - the primary metric: the MI contrast on the pinned grid (PLAN Anchor 2)
   - THE TIER AND THE DIGEST that produced them — e.g. "tier 3, build 8
     `sha256:0d54c192…`". A gap measured on tier 1 and a gap measured on tier 3 are not
     comparable quantities, and a session that mixes them will report a closed gap that
     never closed.

   If the gap is already zero for this slice's scope, say so and move to the next
   unchecked slice rather than inventing work.

   A ZERO GAP IS AMBIGUOUS UNTIL YOU KNOW WHO PRODUCED EACH SIDE. Before recording any
   gap as closed, apply the provenance gate below. Tier and provenance are two different
   axes and you need both: the TIER says which `mgcv` produced the reference, the
   PROVENANCE says whether Polaris independently produced the other side at all. A
   tier-3 zero on a TRANSPORT comparison is a fully authoritative measurement of nothing.

== PROVENANCE GATE (ADR-193 — do this before writing any comparison) ==

5b. Every comparison this routine writes must declare who computed each side.

    a. WRITE THE CLAIM SENTENCE FIRST, in the work order / PLAN slice / ADR, before the
       code:
         "<left> computes <quantity> from <recipe>; <right> computes it via <call>;
          compared on <columns>."
       If you cannot fill that in with two DISTINCT computations, you are building a
       HARNESS, not a parity check. That is legitimate and often required first
       (Anchor 1's "prove the harness on a known-good basis"), but it must say so —
       in the slice title, the PR title, the session log and the ledger.

    b. APPLY THE MECHANICAL TEST TO THE SIGNATURE, BEFORE THE BODY:
         if the function producing one operand takes the other side's payload as an
         input, it is NOT an independent producer.
       Equally, if Polaris SUPPLIED the quantity to `mgcv` (as the `raw`/`paraPen` path
       supplies `X` and `S`), reading it back is ECHO, not parity.

    c. CLASSIFY EVERY COMPARED QUANTITY — provenance is per-column, not per-table:
         INDEPENDENT        — two implementations from the same recipe. The only parity
                              evidence, and the only kind that can genuinely disagree.
         REFERENCE_INTERNAL — two real producers, both the reference. About mgcv, not us.
         ECHO               — we supplied it, the oracle returned it. A no-tampering check.
         TRANSPORT          — one side computed it, the other parsed it. A round-trip check.
         MEASUREMENT        — this engine against itself (rescaled copy, thread axis, own
                              criterion). Stability or invariance, never parity
                              (ADR-267 amendment 2).

    d. DECLARE IT IN THE TYPE: build a `VerificationClaim`
       (`polaris_re.core.verification`) with one `ComparedQuantity` per column, each
       naming both producers, and carry it on the artefact the producer returns —
       `TermExtract.evidence` is the worked example and has NO default, so a new
       producer cannot skip the question.

    e. DO NOT HAND-WRITE THE HEADLINE of any published table. Call
       `evidence_markdown(claim)` and print it above the diffs. Hand-writing that line
       is the exact step that failed twice: slices 1 and 1b both carried accurate prose
       caveats, and the caveat did not travel while the column of `0.000e+00` did.

    f. GATE ANY ASSERTED PARITY CLAIM with `require_parity_evidence(...)`, so a harness
       result cannot satisfy a parity acceptance criterion.

    WHAT COUNTS AS A GOOD SESSION, RESTATED: an INDEPENDENT comparison that DISAGREES is
    a real result and a good outcome — it is the epic working. A table of zeros from an
    ECHO or TRANSPORT comparison is not progress toward parity, however green it looks.
    If this session can only produce the latter, say so plainly and name what would make
    the comparison independent.

== ITERATE ==

6. The loop. Bounded, and every pass is recorded whether it worked or not.

   a. STATE A HYPOTHESIS. One sentence, falsifiable, naming the mechanism — not
      "the basis is wrong" but "our knot vector places the boundary knots at the data
      range where mgcv places them at the outer supplied knots".
   b. CHANGE EXACTLY ONE THING. If you change two and the gap moves, you have learned
      nothing about either.
   c. RE-MEASURE the same metrics from step 5.
   d. RECORD the attempt in `docs/CONFORMANCE_LEDGER.md`: hypothesis, the one change,
      the before/after numbers, and the verdict. INCLUDING FAILURES — the ledger's main
      job is stopping a later session from re-running a dead end.
   e. If the gap closed, go to QUALITY GATE. If not, either form the next hypothesis or
      stop and characterise.

   STOP CONDITIONS — reaching one is a successful session, not a failure:
   - the gap closed, with a derivation for why the fix is right;
   - the gap is characterised with evidence and a named next hypothesis;
   - the wall-clock guardrail is reached.

   NEVER burn the whole session on hypothesis 1. If three passes have not moved it, the
   finding is "this is harder than the slice assumed, and here is what it actually is".
   Write that; it is worth more than a fourth guess.

== THE NEVERS, AND THEY ARE THE POINT OF THIS ROUTINE ==

7. - NEVER widen a tolerance to close a gap. Ever. Derive it or record the disagreement.
     This project refused to widen its way past a failing coverage gate (ADR-188) and the
     maintainer restated the rule on PR #192. A tolerance chosen because it makes a check
     green measures nothing.
   - NEVER tune a constant until it matches `mgcv`. Derive it. If you cannot derive it,
     the honest deliverable is "this constant is fitted, not derived, and here is the
     residual" — which is a finding, not a fix.
   - NEVER edit the oracle, the exchange or a committed reference to make a comparison
     agree. If the exchange must change, re-export it and let the hash guard invalidate
     the old reference; that is what it is for.
   - NEVER use coefficient agreement as an acceptance criterion outside Stage A
     (PLAN Anchor 2). `mgcv` reparameterises; `β` is basis-dependent and `η` is not.
     Comparing coefficients is the mistake that looks most like rigour.
   - NEVER commit real experience data, or an exchange built from it
     (`DATA_LICENSING.md` §1). Derived scalars only.
   - NEVER report a number without THE DIGEST that produced it. Not "the pinned image" —
     the digest. This file has pinned three different builds, and ADR-189 amendment 1 once
     said "in a digest-pinned container" while naming no digest, which left its numbers
     attributable to the wrong build until it was caught. `mgcv_version` is not enough
     either: builds 1-7 share mgcv 1.9.4 and were not host-independent.
   - NEVER commit a number measured on TIER 1 (local apt R). Different mgcv release,
     different BLAS. Tier 1 answers "is this hypothesis coherent"; tier 3 answers "is it
     true". Promoting a tier-1 number because the CI round trip felt slow is the specific
     failure this section exists to prevent, and it costs one minute to avoid.
   - NEVER change an existing test assertion to make it pass.
   - NEVER report a comparison as parity, agreement or "exact" unless TWO INDEPENDENT
     PRODUCERS computed the compared quantity (ADR-193). This is the failure that got
     two consecutive slices past review: slice 1 compared Python's `X`/`S` against
     `mgcv`'s echo of the `X`/`S` Python handed it; slice 1b compared a parse of the R
     payload against that same payload. Both were honestly captioned and both were read
     downstream as parity anyway.
   - NEVER tick a parity acceptance criterion on an ECHO or TRANSPORT comparison, and
     never write a criterion vague enough to allow it ("Stage A exact" — say
     "INDEPENDENT Stage-A comparison exact for `bs=\"cr\"`").
   - NEVER cite `tests/qa/golden_outputs/` as evidence a number is CORRECT. Goldens are
     this engine's own prior output: they detect change, never correctness.

== QUALITY GATE ==

8. uv run ruff format src/ tests/
   uv run ruff check src/ tests/ --fix
   uv run pytest tests/ -v --tb=short -m "not slow"
   uv run pytest tests/qa/ -v --tb=short

   Then the conformance run again.

   THE AUTHORITATIVE GOLDEN GATE IS `tests/qa/test_pipeline_golden.py`, run by the
   `pytest tests/qa/` line above. It prices ALL FIVE committed configs (`flat`, `yrt`,
   `coins`, `policy_cession`, `fw_coins`) through the CLI's own parser and compares
   `golden_runner`'s distilled digest against `tests/qa/golden_outputs/` within tolerance.

   A `polaris price -o` dump is a HUMAN SPOT-CHECK ONLY, and never a byte diff:

     uv run polaris price --inforce data/qa/golden_inforce.csv \
       --config data/qa/golden_config_flat.json -o /tmp/dev_check.json
     # read summary.total_pv_profits_cedant / _reinsurer and confirm they look sane

   **The `-o` dump and `golden_outputs/` are DIFFERENT SCHEMAS** — the dump is the full
   nested result (cohorts / summary / rated_block / per-year arrays), the goldens are a
   distilled digest. Diffing them directly always differs, and doing so produced a false
   four-config "regression" report on PR #180. Do not repeat it.

   `tests/qa/` goldens must be BYTE-IDENTICAL. This engine is new code beside the
   existing one (PLAN Anchor 7); if a golden moves, something was re-pointed that
   should not have been, and that is a stop-and-revert, not a re-baseline.

   mypy is CI's job — do not chase the inherited baseline. Act only on errors your
   change newly introduces.

== DELIVER ==

9. Conventional commit, then:
   - append ONE `perf/history.jsonl` row on the INITIAL open of a PR only (ADR-177,
     step 14b of daily-dev — same rules, including the skip on review-feedback updates)
     — **and NO row at all when the PR modifies nothing under `src/polaris_re/`**
     (ADR-177 **amendment 1**, 2026-08-11), **or when every `src/polaris_re/` file it touches is a
     `*_conformance.py` module outside the perf probe's import closure** (ADR-177
     **amendment 2**, 2026-10-01 — the mechanical check is in the ADR; if it is
     ambiguous, append the row). A docs-only PR appends nothing. This
     is not discretion and does not need re-deriving: the row's job is to detect
     cumulative drift *in the engine*, and a row for a PR that could not have
     moved the engine "is worse than absent — the analyser medians over a
     window, so padding the series with no-op rows dilutes the window and makes
     a real step harder to see" (amendment 1's own words).
     *This line was added 2026-09-15 because the exemption lived only in the
     ADR's amendment, and three PRs (#227, #233, #234) plus four review rounds
     re-argued it from first principles — reasoning it out, measuring it, and
     being told it was "in tension with ADR-177" each time. The operational text
     is where a session actually looks.*
   - push to the environment-designated branch and open a DRAFT PR. **Title the PR for
     what it actually establishes:** `feat(mgcv-parity): slice N — …` only when the
     slice lands an INDEPENDENT comparison; `harness(mgcv-parity): …` when it lands
     plumbing whose columns are ECHO/TRANSPORT, or MEASUREMENT / REFERENCE_INTERNAL only. The distinction currently vanishes at
     the PR-list level, which is where it most needs to be visible.
   - `docs/DEV_SESSION_LOG_{date}_{slug}.md`, with these sections in addition to
     daily-dev's: **Gap Before**, **Gap After**, **Hypotheses Tried** (including the
     failures), **Oracle Version**, and **Provenance** — for every comparison the
     session reports, what produced each side and the per-column classification. A gap
     stated without provenance is not a gap statement.
   - harvest follow-ups into the latest PRODUCT_DIRECTION, with the order-classification
     cap (1st-order promote, 2nd-order NICE-TO-HAVE, 3rd-order parked)
   - update `docs/CONTINUATION_mgcv_parity_engine.md`
   - **REPRODUCE THE SLICE'S DEFINITION OF DONE IN THE PR BODY, AS A CHECKLIST**
     (ADR-209 decision 3). Verbatim from the PLAN, one line per item, each carrying
     either its EVIDENCE — a command, a test name, an ADR section — or an explicit
     "NOT MET, because …". Neither a silent omission nor a bare tick.
     **Why this bullet exists:** until ADR-209 nothing in this routine mentioned the
     DoD at all. The PLAN defined it and no step consumed it, which made it the fourth
     instruction in this epic that read as executable and was not — after
     "mutation-test each" (no method), "a CI dispatch of an existing probe" (the probe
     and the workflow step did not exist), and "this epic advances only when the
     routine is registered" (false for fourteen days, and believed).

10. **MECHANISM BEFORE SLICE** (ADR-241, maintainer 2026-10-03). Before
    registering any new slice for a gap, name the gap's MECHANISM class:
    (i) basis / design, (ii) criterion / formula, (iii) OUTER SEARCH (the
    criterion is right but the search does not reach its minimum — `mgcv`'s
    point scores better under our own criterion, or
    `scripts/gam_outer_solver_landscape_probe.py` shows an overshoot, an
    early stop or a plateau), (iv) other.
    - **Class (iii) is NEVER a new slice and NEVER a new start strategy**
      (no multistart variant, seeded start, best-of-N, two-start rule). It is
      added as a CASE to `PLAN_wood_outer_solver.md` Slice 4's gauntlet, with
      the probe's reading. That epic's solver is what closes it.
    - **CHAIN CAP.** If the slice you are about to register would be the
      THIRD consecutive slice addressing the same mechanism class without a
      structural change to the component that owns it, do not register it.
      Stop, write the chain into the session log, and put it to the maintainer
      as "the structural slice is X; here is why it has not been taken".
      Precedent: ladder 3c -> 3d -> 3e -> 3f, all class (iii), all start
      strategies, while the structural fix sat registered as parity slice 8
      since 2026-09-05.
    - **OLDER STRUCTURAL BEATS NEWER PATCH.** When a newly opened gap and an
      already-registered slice share a mechanism, the older slice owns it.
      Registering a newer, narrower slice for it is the spiral, not progress.

11. **A GAP YOU OPEN IS CLOSED OR REGISTERED — never merely filed** (ADR-209
    decision 1) — after step 10 has classified it. If this session opens a gap it does not close, **add it to
    `PLAN_mgcv_parity_engine.md` as a slice, with a release condition**, using the
    letter-suffix convention (5b, 5c) so slice numbers do not renumber. An entry in a
    CONTINUATION "Open questions" list is a note, not a registration: **the work
    selection rule cannot reach it.** The assembler was named as a blocker by three
    ADRs and built zero times for exactly this reason; registering it as slice 5b got
    it delivered in a day.

12. **RUN IT IF IT IS UNDER AN HOUR** (ADR-209 decision 2). A measurement this session
    or a review can name, costing under an hour, is **run** — not filed. Filing it
    requires stating why it could not be run. Precedent, and the label was a
    reviewer's own: PR #212's round-2 review named a twenty-minute localisation
    "follow-on, not a blocker". It sat a day; run, it localised the epic's blocker to
    one line, and then to a second independent defect.

== GUARDRAILS ==

- NEVER merge your own PR. Draft only.
- The conformance CI gate blocks on levels 1-3 and annotates 4-5. Do not narrow
  `REQUIRED_LEVELS` to go green; widening it is a reviewable edit, narrowing it is the
  move the epic has already refused twice.
- One slice per session. If a slice proves larger than the PLAN assumed, say so and ship
  the part that stands alone — do not half-build a basis.
- If uncertain about the mathematics, document the uncertainty and mark the code TODO.
  Do NOT guess at a penalty derivation. A wrong `S` that fits is worse than no `S`.
- Wall clock: if the session would exceed its budget, stop at a stop condition from step
  6 and write the characterisation. An unfinished measurement recorded honestly is worth
  more than a rushed fix.
```

---

## The conformance ledger

`docs/CONFORMANCE_LEDGER.md`, append-only, one row per hypothesis tried:

| date | slice | hypothesis | the one change | metric | before | after | tier + digest | verdict |
|---|---|---|---|---|---|---|---|---|

The `tier + digest` column is not bookkeeping. Without it, a row measured on local apt R
and a row measured on the pinned image read identically, and the ledger's whole purpose —
stopping session N+3 from re-running session N's dead end — depends on a later reader being
able to tell whether a "no movement" verdict was a real result or a tier-1 artefact.

**Why it exists.** This epic will involve reading `mgcv`'s constraint and reparameterisation
machinery and getting it wrong several times. Without a ledger, session N+3 re-runs session
N's dead end and calls it new information. The failures are the reusable part.

## What the routine may and may not decide

**May decide:** which hypothesis to test next; how to structure a basis module; what
tolerance a *newly measured* quantity is compared against, provided the tolerance is
derived and the derivation is written down.

**May not decide:** whether a term belongs in the target model form; the duration
treatment on real data (band as factor, or band as ordered numeric via a representative
value) — that is a modelling judgement the maintainer has reserved; whether to relax an
acceptance criterion; whether `select = TRUE` or `bam(discrete = TRUE)` enter scope early.

## Budget

1 run/day, alongside the existing nightly / daily-dev / pr-review / qa-on-pr set. This
routine replaces daily-dev's slot on days when the parity epic is the active work rather
than adding to it — the ACTIVE EPIC rule means only one of them has work to do.
