# Runbook: the ILEC trial on `hgam`

**For:** the maintainer, on their own machine. **Decision record:** ADR-270.
**Question it answers:** on real ILEC cells, does `hgam`'s `gam` (REML) agree with R's `mgcv`, above all on
the three cells where the deleted engine missed a gate in October 2026
(`MEASUREMENT_gam_real_data_trial_ilec.md`)?

The ILEC file and everything in the work folder stay on that machine. The output file holds only sizes,
timings, convergence flags and differences, and the script refuses to write anything else.

## Before you start

- R with `mgcv` 1.9.2 or later and `jsonlite`. October used `mgcv` 1.9.4 on R 4.6.1:
  `Rscript -e 'packageVersion("mgcv"); packageVersion("jsonlite")'`
- `uv sync --all-extras`, which installs `hgam`, 0.5.1 or later. Run it again if you set up earlier.
- Mains power and few other apps: `mgcv` held up to 12 GB on these cells in October.

## Run

```bash
export ILEC="/path/to/ILEC_2012_19 - 20240429.txt"
caffeinate -i uv run python scripts/gam_ilec_trial.py \
  --ilec "$ILEC" --work ~/ilec_trial_work --out ~/gam_ilec_trial.json --cells T1_mid
```

That is the control: it should take minutes and miss no gate. Then run the same command without
`--cells T1_mid`. It skips what is done and adds `S2_mid`, `S3_mid` and `T3b_mid`.

**Time.** In October `mgcv` took 24 minutes, 46 minutes and 3.2 hours on those three, under emulation in
Docker. R running natively should be faster, but that is untested. `hgam` took
11 minutes and 3 GB on 768,000 made-up cells with `S3`'s formula, on a cloud machine.

**If it stops,** run the same command again. Every finished step is kept, also between `hgam` versions,
where only `hgam`'s side is refitted. To redo a cell, delete its folder in the work folder. Use a new
work folder for a different ILEC file.

`--cells all` runs all 14 cells that were fitted on both sides in October, coarse and mid.
Left out: `full`, where `mgcv` ran out of memory on six of eight, and `S1`, whose binomial response cannot
hold cells with more deaths than exposure.

## Read the table

```
                      eta<0.02  eta/se<=.1     edf<1   se<0.02  gates missed
S2_mid     October     3.7e-02    1.0e-01   6.3e-02   7.5e-03  eta, scaled
S2_mid     hgam        ...
           same sp     ...
```

- **October / hgam:** the largest difference from `mgcv` for each engine. The gates are October's.
- **same sp:** `mgcv` evaluated at `hgam`'s smoothing parameters. This explains a miss and is not a gate.
  - Tiny here with a miss above: both fit the same model, and each search stopped at a different point on
    a flat stretch of the REML score. A positive score difference means `mgcv`'s point is the better one.
    `S2_mid` did this on made-up data with `hgam` 0.5.0. 0.5.1 fixed the cause, so there it should agree.
  - Not tiny: the two fit different models. Check `mgcv`'s version, then report it to `hgam`.
- **coefficients:** printed only when the two designs differ in width. One fewer in `hgam` is expected for
  `S2`, `S3` and `T3a`, where `hgam` drops a redundant column. More in `hgam` points to an `mgcv` older than
  1.9.2, which drops `ti()` columns where the age by duration grid has gaps (ADR-270).
- **NOT October's data:** the cell count differs, so the October row is not comparable.

Agreement on `eta`, `se`, `edf` and the smoothing parameters is parity evidence. The `same sp` row is not
(ADR-193), and the script prints that above the table.

## Afterwards

1. Read the output file through. It should hold sizes, timings and differences only.
2. Decide whether to commit it, as `docs/measurements/gam_ilec_trial_<date>.json` with a written reading.
   That is a separate decision: `DATA_LICENSING.md` §5b says to revisit publishing ILEC findings if the SOA
   had not answered by 2026-11-06.
3. Delete the work folder. It holds cells derived from the ILEC data.
