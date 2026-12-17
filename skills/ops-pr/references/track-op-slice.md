# One architecture or dtype slice

Use C7 for one operator architecture, dtype or epilogue. Verify live roadmap
ownership and open PR overlap. Confirm any new public API with the maintainers.
Review implementation, tests and docs together. Preflight blocks changes over
1,500 lines without an explicit slice override. The absolute limit is 5,000.

1. Implement host validation, tiling and asynchronous launch with the matching
   kernel and headers. Follow the target's license and header conventions.
2. Add a CPU golden, device wrapper, parameter validation and data-driven tests.
   Include exceptional values and representative captured workloads.
3. Update the operator README and relevant API support matrix.
4. Run the target build and tests on real hardware. Keep commands, logs and
   hashes under `$WORK_DIR`. Run structured verification with `--category C7`,
   `--tier npu_real`, `--mode green_only` or `red_green`, and
   `--hardware-evidence "$WORK_DIR/hardware.json"`.

Supply `--kernel-report "$WORK_DIR/kernel.json"` to verification and preflight.
One candidate must pass captured, random and edge cases with at least two
reproducible outputs each, no wider storage, finite errors within the bound and
zero nonfinite mismatches. Include numerical error measurements in the testing
section. For performance claims or optional paired timings also apply P-AH1
through P-AH5 and supply `--perf-evidence "$WORK_DIR/perf.json"` at both stages.
