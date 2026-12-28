#!/usr/bin/env Rscript
# The mgcv side of scripts/gam_ilec_trial.py (docs/RUNBOOK_gam_ilec_trial.md, ADR-270).
#
#   Rscript gam_ilec_trial.R <cells.csv> <spec.json> <out.json>
#       fits the spec's formula with mgcv::gam(method = "REML"). Reads nothing hgam produced.
#   Rscript gam_ilec_trial.R <cells.csv> <spec.json> <out.json> <hgam_sp.json>
#       evaluates the same model at hgam's smoothing parameters instead of searching.
#
# spec.json: {formula, family, select, factors: {name: [levels in order]}}
# The output carries per-row values. It is a scratch file and stays on the machine that made it.
suppressPackageStartupMessages({ library(mgcv); library(jsonlite) })

argv <- commandArgs(trailingOnly = TRUE)
stopifnot(length(argv) %in% c(3, 4))
spec <- read_json(argv[[2]])
cells <- read.csv(argv[[1]], stringsAsFactors = FALSE)
for (nm in names(spec$factors))
  cells[[nm]] <- factor(cells[[nm]], levels = unlist(spec$factors[[nm]]))
sp <- if (length(argv) == 4) 10^unlist(read_json(argv[[4]])$log10_sp) else NULL

seconds <- system.time(
  m <- gam(as.formula(spec$formula), data = cells, family = match.fun(spec$family)(),
           method = "REML", select = isTRUE(spec$select), sp = sp)
)[["elapsed"]]

out <- list(
  r_version = paste(R.version$major, R.version$minor, sep = "."),
  mgcv_version = as.character(packageVersion("mgcv")),
  eta = as.numeric(m$linear.predictors),
  se = as.numeric(predict(m, se.fit = TRUE)$se.fit),
  edf_total = sum(m$edf),
  smooths = lapply(m$smooth, function(s)
    list(label = s$label, edf = sum(m$edf[s$first.para:s$last.para]))),
  # with sp supplied, m$sp is empty and these are the values it was given
  log10_sp = I(as.numeric(log10(if (is.null(sp)) m$sp else sp))),
  reml_score = as.numeric(m$gcv.ubre),
  n_coef = length(coef(m)),
  converged = isTRUE(m$converged) &&
    (is.null(m$outer.info$conv) || m$outer.info$conv == "full convergence"),
  iterations = if (is.null(m$outer.info$iter)) 0L else as.integer(m$outer.info$iter),
  fit_seconds = seconds
)
# renamed into place, so an interrupted run never leaves a half-written result
write_json(out, paste0(argv[[3]], ".part"), digits = NA, auto_unbox = TRUE)
invisible(file.rename(paste0(argv[[3]], ".part"), argv[[3]]))
