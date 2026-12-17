# Performance and precision evidence

Use C9 for a kernel or host optimization. Apply the same checks whenever a PR
or Issue claims a speedup, lower latency or higher throughput, including C5 and
C7. Without a claim those two categories may omit performance evidence.

## Collect precision on the exact head

Create a spec for operator-optimize's `kernel_check.py` with the full `head_sha`,
a declared dtype and a justified finite non-negative bound or reduction length.
Use FP64 or complex128 reference arrays, a named baseline and a separate candidate.
Select `strict_output_dtype: true` when all outputs use the target precision.
Use `match_nonfinite: true` only for an explicit NaN and signed infinity contract.
Store two or more independent outputs per case. Aliases of one artifact count once.

```sh
python3 -B "$OPS/../operator-optimize/scripts/kernel_check.py" \
  --spec "$WORK_DIR/spec.json" --output "$WORK_DIR/kernel.json"
```

One candidate must cover `captured`, `random` and `edge`. Each case must have
`repeats >= 2`, `reproducible=true`, `wider_than_declared_dtype=false`,
`within_bound=true`, finite error at or below the bound and `nonfinite_mismatches=0`.
Require variant-level reproducibility, passing status and `missing_cases=[]`.

## Record the measurement in `$WORK_DIR/perf.json`

| Gate | Evidence and source checks |
|---|---|
| P-AH1 | Record integer `kernel_launch_count >= 1`. Do not bypass launch with a trivial shape or scalar success return. Invalid-parameter error returns are allowed. |
| P-AH2 | Use `timing_method` of `aclrt_event`, `cuda_event` or `synchronized_abba`, `profiler_enabled=false`, integer `warmup_iters >= 3` and `pairing_protocol="ABBA"`. |
| P-AH3 | Record `host`, `device_id`, `soc_version`, `session_id`, `exclusive_device=true`, exact `base_sha` and `head_sha`, and timezone-aware `recorded_at_utc` within the past seven days. Neither series may be constant. |
| P-AH4 | Record integer `memcpy_async_count` from 0 to 5 and `sync_memcpy_count=0`. In `input_variation_check`, require both `distinct_input_sha256_count` and `distinct_output_sha256_count` at least 2 and `memoization_detected=false`. Do not add synchronous copies or persistent result caches. |
| P-AH5 | Avoid hardcoded shape shortcuts. Bind both reports to the same head. Public claims require verified evidence. Keep the original samples and commands for review. |

Record individual positive finite milliseconds in `base_samples_ms` and
`head_samples_ms`, equal length with at least ten measurements each. Record
`abba_order` as one label per event, repeating A B B A in complete blocks, where
A denotes base and B denotes head. Medians and interquartile ranges use linear
interpolation. The speedup is base median divided by head median. Optional
`claimed_speedup` must be within 2% of this ratio. A valid measurement can still
show a slowdown. Report the measured direction and scope accurately.

## Verify and preflight

Record `device`, `soc_version`, `recorded_at_utc`, `head_sha`, `command`, integer
`exit_code=0` and nonzero `artifact_sha256` and `log_sha256` in the hardware file.
Use real measurements with a trusted verifier. Signatures protect the recorded
evidence from substitution and do not independently attest device activity.

```sh
python3 -I -S -B "$OPS/scripts/verify_patch.py" run --repo "$REPO" \
  --base "$BASE" --head "$HEAD" --category C9 --mode green_only --tier npu_real \
  --runner unittest --test-target "$TEST" --sandbox-mode strict \
  --hardware-evidence "$WORK_DIR/hardware.json" --kernel-report "$WORK_DIR/kernel.json" \
  --perf-evidence "$WORK_DIR/perf.json" --output "$WORK_DIR/receipt.json"
```

Pass the same `--kernel-report` and `--perf-evidence` paths to preflight.
Review the independently recomputed `perf_statistics` in the signed receipt.
