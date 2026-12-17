# Classify an operator change

Read the target repository's own contribution rules at the chosen base commit.
Check the Issue, files and symbols before editing. Recheck both endpoints of a
rename. An exact file or linked-Issue collision blocks submission. Inspect title
overlap warnings manually. Treat static audit findings as hypotheses until reproduced.

| Category | Slug | Scope | Default tier | Mode | Changed lines |
|---|---|---|---|---|---:|
| C1 | build-ci-scripts | Build and packaging scripts | cpu_local | red_green | 300 |
| C2 | test-harness-tools | Test and profiling tools | cpu_local | red_green | 300 |
| C3 | host-contract-parity | Validation and launch status | static_plus_ci | red_green | 500 |
| C4 | index-overflow-safety | Size, stride and offset arithmetic | static_plus_ci | red_green | 500 |
| C5 | numerical-edge-kernel | Numerical defects | npu_real | red_green | 600 |
| C6 | ut-golden-regression | Golden references and regression cases | static_plus_ci | green_only or red_green | 600 |
| C7 | op-arch-dtype-slice | One operator slice with tests and docs | npu_real | green_only or red_green | 1,500 |
| C8 | doc-contract-example | Contracts, links and examples | cpu_local | doc_only for pure docs, otherwise execute tests | 300 |
| C9 | perf-kernel-opt | Host or kernel performance | npu_real | green_only or red_green | 800 |

Limits count additions plus deletions. They are advisory except for the C7 preflight
limit, which needs an explicit override, and the absolute 5,000-line limit.
C6 also accepts CPU verification. Do not submit cosmetic changes or weaken tests.

C5, C7 and C9 require real hardware evidence and a reproducible, full-coverage
kernel report. C5, C6, C7 and C9 require quantitative error measurements in the
testing section. C9, any supplied performance evidence and any performance claim
trigger all five performance checks. Keep runtime artifacts in `$WORK_DIR`.
