# Polaris GAM — user guide

`polaris_re.gam` fits `mgcv`-style GAM formulas on Polars DataFrames. The fitting is done by the
published [`hgam`](https://pypi.org/project/hgam/) package; Polaris RE adds a thin adapter
(`polaris_re.gam.hgam_adapter`: Polars in, Polaris exceptions out) and the improvement-surface,
fit-report and cost-estimate helpers the dashboard uses.

> **What stands behind the numbers.** `hgam` compares its fits with R's `mgcv` in
> [its own repository](https://github.com/jonathancrawford05/hgam), against reference results its CI
> regenerates with a pinned `mgcv` 1.9-4. Polaris RE does not re-run that comparison (ADR-269).
> `hgam` is **not** a complete `mgcv`: what it has not ported is refused by name, never
> approximated, and nothing here is a guarantee about your model.

## 1. Install

`hgam` is an optional extra, because it is GPL-2.0-or-later while Polaris RE is MIT
([THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)).

```bash
git clone https://github.com/jonathancrawford05/polaris-re.git
cd polaris-re
uv sync --all-extras        # or: uv sync --extra hgam
```

Without it, `import polaris_re.gam` still works and `polaris_re.gam.gam` raises an `ImportError` that
says how to install it. R is not needed.

## 2. A worked example, end to end

The data are synthetic mortality-style counts (`scripts/gam_guide_example_data.py`; not
experience data): 800 training cells with `deaths`, `age`, `duration`, `sex` and
`log_exposure`, plus 60 held-out rows.

```python
from polaris_re.gam import GUIDE_FAMILY, GUIDE_FORMULA, gam, load_guide_example

train, new = load_guide_example()
print(GUIDE_FORMULA)
fit = gam(GUIDE_FORMULA, train, GUIDE_FAMILY)
```

`gam(formula, data, family)` takes an `mgcv` formula string and a Polars DataFrame. The smoothing
parameters come from a deterministic REML search; `fit.converged` says whether it met its criterion.
String and categorical columns are factors with their levels in R's order, an `Enum` keeps its
declared order, and the first level is the reference.

### Summary

```python
print(fit.summary())
```

reports per-smooth `edf` and `log10(sp)`, the scale, the REML score, deviance explained, `n` and the
search's convergence, and names any smooth whose basis is saturated. Smooth-term p-values are shown
only where `hgam` has ported the test; the printed footer says which.

### Predict, with standard errors

```python
link, link_se = fit.predict(new, "link", se_fit=True)
rate, rate_se = fit.predict(new, "response", se_fit=True)
_, link_se_c = fit.predict(new, "link", se_fit=True, unconditional=True)
print(rate[:3], rate_se[:3])
```

`predict` takes a DataFrame with the training covariates (and the offset column, if the formula has
one). `se_fit=True` is `predict.gam(..., se.fit=TRUE)`: the Bayesian posterior covariance `Vp`,
scaled by the fitted dispersion. `unconditional=True` adds the Wood-Pya-Säfken
smoothing-parameter-uncertainty correction (`Vc`), which `hgam`'s CI compares with `mgcv` since 0.5.0. It
is refused for a `gam` fit with an `fs` or `t2` term, or with a dropped coefficient (section 5). A factor
level not seen in training is refused.

### Large data

```python
big = gam(GUIDE_FORMULA, train, GUIDE_FAMILY, method="fREML", discrete=True)
print(big.converged, big.edf_total)
```

This is `mgcv`'s `bam(method="fREML", discrete=TRUE)`, which bins covariates and never forms the full
design. Check `converged`: a `bam` fit that stopped early can be far off. `unconditional=True`
works for these fits too, from `hgam` 0.5.0.

## 3. Choosing the family

`"gaussian"`, `"poisson"`, `"quasipoisson"`, `"binomial"`, `"quasibinomial"` or `"Gamma"`, optionally
with a link (`'binomial(link="cloglog")'`). `weights="col"` names a prior-weights column;
`offset(col)` in the formula (or `offset="col"`) names an offset. For counts with an exposure, put
`offset(log_exposure)` in the formula, as the example does.

## 4. Things that are different from R

- **REML scores are not comparable across packages** for non-Gaussian or weighted fits: an additive
  constant differs (ADR-231).
- **Compare curves, not `log10(sp)`.** On `select=TRUE` and on terms the data barely need, the REML
  surface is flat in `sp` while `eta` and `edf` agree.
- **Coefficients are not comparable**: `mgcv` reparameterises. Compare `eta`, `edf` and `se.fit`.
- **Deviance explained differs between `gam` and `bam` when there is an offset**, as in `mgcv`: `bam`'s
  null model ignores the offset and `gam`'s keeps it (ADR-268). Do not compare the two.

## 5. What is supported, and what is refused

`hgam`'s [SCOPE.md](https://github.com/jonathancrawford05/hgam/blob/main/docs/SCOPE.md) and
[CHANGELOG.md](https://github.com/jonathancrawford05/hgam/blob/main/CHANGELOG.md) list what it
supports. In a formula that includes `s()` with `cr`, `cs`, `tp`, `ts`, `ps` and `cc` bases and a
numeric or factor `by=`, `s(f, bs="re")`, `sz` and `fs` factor smooths, `ti()`, `te()`, `t2()`,
factors and `a:b`, numeric columns and `offset(col)`.

`s(x) + s(x, by=f)` (with or without `f`) has one direction the data cannot identify. It is fitted by
dropping one coefficient, with a warning. The fitted curves are valid, but the edf of the separate terms
should not be read. To avoid it, write `f + s(x, by=f)`.

These raise `PolarisValidationError` with the construct named:

| refused | what to do |
|---|---|
| `log(x)`, `poly(x, 2)` and other transformed terms | transform the column in Polars first |
| `a*b` | write `a + b + a:b` |
| `s(x, z)` | use `te(x, z)` or `ti(x, z)` |
| `bs="gp"` and any other basis not listed above | use a listed basis |
| `sp=` or `fx=` inside a smooth | not supported |
| `select=True` with a factor-`by` smooth AND another smooth of the same covariate | use one smooth per covariate, or fit without `select=True` |
| a missing value, or a factor level not seen in training | clean the column; the message names it |

A fit that fails numerically raises `PolarisComputationError` instead.

## 6. In the dashboard

The experience-improvement page fits the user's data through the same function and adds partial
effects, an improvement surface and a run-time estimate (ADR-262, ADR-263, ADR-268). Nothing it shows
feeds pricing. On 8 calendar years of data or fewer it warns that its 95% band can be too narrow
(ADR-281, amendment 1).

## 7. Before ADR-269

Until December 2026 this package held its own GAM engine, and this guide described that engine's
smaller verified subset. The engine moved to `hgam`. Its generated comparison with `mgcv` is kept as a
record in [GAM_PARITY_REPORT.md](GAM_PARITY_REPORT.md); it says nothing about the installed `hgam`.
