# Host contracts, overflow and reference correctness

Check the target repository's contribution rules at the chosen base. Keep
validation order, asynchronous launch semantics and existing tests intact.

- C3 checks host validation, resource cleanup and launch error propagation.
  Distinguish invalid parameters from trivial inputs. Return the documented
  error for invalid values. A new zero-size or scalar success shortcut needs review.
- C4 checks strides, offsets and shape arithmetic. Widen operands before
  multiplication and test overflow boundaries on the host.
- C5 covers numerical kernel defects, including NaN propagation, signed infinities,
  subnormal values, extreme reductions and complex components. Reproduce the
  failing case on base and verify the correction on the target device.
- C6 covers CPU golden fixes and regression data. Keep changes in tests or
  documentation and preserve existing cases.

Use `red_green` for C3–C5 with a structured runner. C3 and C4 require at least
`static_plus_ci`. C6 may use `green_only` with CPU tests. Include quantitative
error measurements under `测试` or `testing` for C5 and C6.

C5 requires `npu_real` and `--hardware-evidence "$WORK_DIR/hardware.json"`.
Compare against FP64 or complex128 with the operator-optimize kernel checker.
Require one candidate covering captured, random and edge shapes, at least two
reproducible runs per case, no wider storage, bounded finite errors and zero
nonfinite mismatches. Pass `--kernel-report "$WORK_DIR/kernel.json"` to both
verification and preflight. For a performance claim also supply
`--perf-evidence "$WORK_DIR/perf.json"` and explicitly bind both reports to
the same head. Keep all outputs under `$WORK_DIR`.
