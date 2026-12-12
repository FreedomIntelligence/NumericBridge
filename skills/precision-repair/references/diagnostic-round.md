# Bounded diagnostic rounds

Use [diagnostic_round.py](../scripts/diagnostic_round.py) to make repeatable launch/stop decisions when original acceptance has not passed. Keep the ledger beside `diagnosis.json` (which still owns hypotheses, findings, and draft decisions). Never use the ledger to launch jobs or alter the original verdict.

```sh
python scripts/diagnostic_round.py round --input diagnostic-round.json
python scripts/diagnostic_round.py probe --input probe-control.json
```

## Plan, spend and resume

### Ledger schema (v1 JSON)

| Field | Value |
|---|---|
| `schema_version` | `1` |
| `trigger` | Acceptance `verdict: "fail"` or `"noise_limited"` + `evidence` (report ref), or a `native_failure` object (below) |
| `accelerator_seconds_limit`, `check_limit` | Approved integer limits for this round (count accelerator-seconds across all devices) |
| `prior_accelerator_seconds`, `prior_checks` | Optional spend/count outside `checks` charged to this budget (never double-count) |
| `checks` | Checks in execution order, including negative, interrupted, and blocked checks |
| `bounded_delivery` | Optional `established`, `not_established`, `reopen_when`, and nonempty `evidence` list |

**Native failure trigger** (supported native run fails before acceptance; requires original failure + separate reproduction under comparable conditions showing the same failure—a log label alone is insufficient; no acceptance verdict exists yet):

```json
{"kind":"native_failure","evidence":"original/summary.json","reproduction":"repeat/summary.json"}
```

Save this object to a JSON file and pass its file path to `diagnosis_state.py init --native-failure FILE`, and embed the same object as `trigger` in the ledger.

### Check fields & dependencies

- **Required fields**: `id`, `kind` (`offline`, `native`, `probe`), `phase`, `fingerprint` (must be a **64-char lowercase hex SHA-256** digest), `question`, `on_match`, `on_mismatch`, `estimated_accelerator_seconds`.
- **Resource & estimate bounds**: Optional `resource` defaults to `cpu` for `offline`, `accelerator` otherwise (`offline` is always `cpu`). Set `resource: "cpu"` for CPU-native runs/taps; `estimated_accelerator_seconds` must be `0` for `cpu` and `>= 1` for `accelerator`.
- **Branching & fingerprinting**: `on_match` and `on_mismatch` must produce distinct next decisions. Hash inputs, runtime, batch/coordinates, method, and factor under test to build the SHA-256 `fingerprint` (a new label never justifies re-running a negative).
- **Dependencies** (never put one prerequisite in both lists):
  - `depends_on`: consumes usable results from earlier checks.
  - `after`: waits for an earlier check to settle even if unusable; marks the follow-up **diagnostic-only** (crash/capture debugging, never original attribution).
- Order cheap, independent checks ahead of broad native sweeps.

### Check states

| State | Rules |
|---|---|
| `planned` | Eligible when dependencies and budget allow. When a finished check already exists with the same `fingerprint` and a usable `match`/`mismatch` (plus passing exact control for `probe`), the tool emits output field `reused` instead of recommending a relaunch. `unusable_prior_result` / `unusable_dependency` block relaunch—replan from independent evidence or materially change the method first. |
| `running` | Attach `job_receipt`. Reconcile the native process first (a wrapper timeout is not terminal). One independent check may run alongside existing reservations; dependents wait. |
| `finished` | Record `actual_accelerator_seconds`, `outcome` (`match`, `mismatch`, `inconclusive`), `evidence` (≥ 1 ref), and `probe_control` (for `probe`). Crashed probes without paired receipts are `inconclusive`, never attribution. Tool-computed output fields: `settled` (outcome/evidence preserved while budget is charged), `usable_result` (set to `false` by the tool when `outcome` is `inconclusive`, `probe_control` is unverified, `after` is set, or a dependency is unusable—preventing reuse and blocking `depends_on`), and `diagnostic_only` (set for `after` follow-ups). Charge all deliberate repeats inside one check. |
| `blocked` | Record `blocker` (`access`, `resource_scope`, `missing_evidence`) and concrete `detail` (the tool sets `budget` for budget-blocked checks). Increase limits only with an explicit new resource grant. |

### Actions & delivery boundaries

- `run_check` recommends the first eligible `planned` check (update state upon launch).
- `reconcile_running` reconciles active jobs without authorizing duplicate launches.
- `summarize` requests either the supported boundary or a new discriminating check.
- `deliver_bounded` requires zero running/eligible checks plus explicit evidence, limits, and restart condition. Put diagnostic-only/unusable results in fault notes, **never** in `bounded_delivery.evidence` for original attribution.
- Verify all open hypotheses via `diagnosis_state.py audit` (this ledger does not replace it). Bounded findings never alter the original verdict or fabricate one for a native failure; claiming a pass requires rerunning acceptance on the original supported workload.

## Exact same-side probe control

Before attributing a difference from an instrumented native path, pair a small **untapped** run with a **tapped** run on the **same side** (`probe-control.json`, v1 JSON with `untapped` and `tapped` receipts):

| Receipt field | Meaning |
|---|---|
| `side`, `run_id`, `evidence` | Same `side`, distinct `run_id`, and distinct `evidence` native receipt references |
| `workload_sha256`, `runtime_sha256`, `schedule_sha256`, `coordinates_sha256` | SHA-256 of actual inputs, shared runtime/config (excluding probe), observed native schedule, and paired endpoint coordinates |
| `expected`, `observed`, `endpoint_sha256` | Pilot endpoint counts and canonical-byte SHA-256 in coordinate order (e.g., serving scores or SFT gradients); requires full coverage of the declared pilot across all contributing ranks |

**Gate rules:**
- v1 requires identical `endpoint_sha256` and full, equal pilot coverage. Any schedule/endpoint/coordinate change or incomplete pilot invalidates attribution even if summary metrics agree.
- Never repack the original batch or treat a different execution path as a no-op control.
- For genuinely noisy native paths, use repeated no-probe runs under the [repeat-noise policy](../../precision-compare/references/acceptance.md) and mark unverified captures diagnostic-only.
- The tool validates receipt consistency (not raw tensor bytes); archive native receipts for replay.
