# Build and test harness regressions

C1 covers build scripts, packaging, CMake and dependency checks. Test quoted paths,
multiline arguments and missing headers. C2 covers test runners, input generation,
CSV parsing, profiling helpers and experimental utilities. Check BOM handling,
empty inputs, case alignment, nonfinite measurements and error propagation.
Keep production operator changes in the appropriate operator category.

Use a deterministic regression and the smallest change that fixes its root cause.
Preserve existing assertions, tolerances, CSV rows and protected CI files.
Do not touch deprecated `op_kernel/*_apt.cpp` files or refactor unrelated shared
helpers (e.g., `tensor_list_operate.h`) beyond the defect scope. Ensure Python
host tests stay Python 3.9 compatible (no `enterContext`/`enterClassContext`),
pass `newline=""` when opening CSV files, resolve compilers via `CXX` with
`g++`/`clang++` fallback, and avoid brittle full-command or hardcoded row-count
assertions. In C++ GTest harnesses, always check `RunCompareData(...)` return
values and wrap `ASSERT_*`-bearing helpers in `ASSERT_NO_FATAL_FAILURE(...)`
(double-parenthesizing multi-argument template calls). Run an isolated-context
diff review before pushing. For a shell or C++ reproducer, expose the result as
a structured test case.

```sh
python3 -I -S -B "$OPS/scripts/verify_patch.py" run --repo "$REPO" \
  --base "$BASE" --head "$HEAD" --category C2 --mode red_green --tier cpu_local \
  --runner unittest --test-file "$TEST" --test-target "$TEST" --sandbox-mode strict \
  --output "$WORK_DIR/receipt.json"
```

Repeat `--test-file` for every new regression file to overlay on base. Use the
same targets on both sides. Missing commands, collection failures and zero tests
cannot establish a regression. Check the failing case IDs against the passing
head IDs. Keep logs and the preflight report in `$WORK_DIR`.
