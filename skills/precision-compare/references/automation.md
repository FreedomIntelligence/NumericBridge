# Durable two-side execution

Run these commands from a pinned NumericBridge checkout (or, for core tools, the installed Compare `scripts/` directory). The caller must confirm access, budget, and whether detached execution is allowed. These tools never grant access, schedule devices, install software, or submit contributions.

## Bind and run

1. **Plan the DAG** (`python -B -m tools.workflow init` or hand-authored plan).
   - Keep Side A and Side B independent until comparison.
   - Split model preparation (with hash verification), native preflight, capture, repeat, and comparison into separate resumable stages.
2. **Bind host overrides** in `bindings.json` (keyed by stage ID) with literal `argv` or `remote_profile`, declared `inputs`, `outputs`, and task-owned checks. Never mark a template runnable with unresolved commands. Validate offline:
   ```sh
   python -B -m tools.workflow bind --plan template.json --bindings bindings.json --output plan.json
   python -B -m tools.workflow status --plan plan.json --workspace PRIVATE_WORKSPACE
   ```
3. **Execute** using the matching mode:
   - **Detached controller** (requires explicit background authorization; run on a persistent POSIX host, never a detached process on a queue-managed login node):
     ```sh
     python -B -m tools.workflow_controller start --plan plan.json --workspace PRIVATE_WORKSPACE --seconds 7200 --jobs 2
     ```
   - **Supervised watch**: `python -B -m tools.workflow watch --plan plan.json --workspace PRIVATE_WORKSPACE --watch-seconds 7200 --jobs 2`
   - **Single pass / read-only**: `workflow run` advances one pass; `workflow status` launches and probes nothing.

**Recovery rules:**
- Keep the plan, workspace, and controller JSON report in the case checkpoint.
- Restart the same controller with its recorded paths only if the **controller host** reboots or its process dies (a browser disconnect is not a reboot). No daemon, queue access, or unbounded retry is implied.

### Remote stage contract

Replace stage `argv`/`execution` with `remote_profile: "profiles/A-download.json"`, set `outputs: {"receipt":"remote.json"}`, and give the stage controller `timeout` enough headroom for an SSH status round trip (≥ 40 s recommended). Profiles are trusted local config, never peer-provided data.

| Profile field | Contract |
|---|---|
| Identity & paths | `schema_version: 1`, authorized `host`, absolute worker `python`, absolute private `state_dir` (one stable dir per logical stage, existing parent), absolute pinned NumericBridge `checkout`, and `worker_revision` (Git SHA for SSH). Never swap the stage root to bypass a reservation. |
| `argv` | Absolute executable + optional `{run}` placeholder. Must run in the **foreground** (never another detached launcher) and write its readiness JSON only after native work settles (e.g., all shard hashes verified → `{run}/ready.json`). |
| Bounds & checks | `timeout_seconds` bounds the native process; `readiness` matches exact JSON under `{run}` (e.g., `{"path":"ready.json","equals":{"ready":true,"verified_shards":16}}`); optional `inputs` pins remote files by SHA-256. Keep raw evidence under the worker's private root; controller receives only the receipt. |
| Retries | Optional `max_attempts` (≤ 4) + allowlisted `retry_exit_codes` apply only after a verified retryable terminal exit; downloads must reuse verified shards. Unknown outcomes, connectivity loss, unverified PIDs, or SSH exits never authorize a fresh launch or grant change. |

**Reconciliation:**
- Live/unreachable reservation → `observe_remote`; the controller reconciles it while advancing independent stages.
- Terminal receipt + passing output checks unlocks dependents.
- Unknown reservation → stop without refreshing; never edit the plan, switch workspaces, or delete receipts to bypass reconciliation.
- Legacy bare PID/launcher records predate this protocol: verify/adopt their evidence with the original adapter before creating a new remote stage.

## Native vLLM worker

`python -B -m tools.native_vllm --profile NATIVE.json` validates the isolated interpreter, run space, fixed model manifest/caches, imports, and hardware (installs and downloads nothing). Add `--execute --run-dir {run}` to launch the case's **trusted collector** in the foreground.

| Profile setting | Contract |
|---|---|
| `hardware` & devices | `910c` (`device_mode: "logic-id"`, cross-checks Chip Logic ID, chip/physical inventory, and runtime count) or `b200` (explicit `index`/`uuid`, checks ordered CUDA UUIDs against exact physical GPUs). Select `devices` from grant-approved `approved_devices`. Busy/ambiguous inventory is a blocker, never license to pick another device; host queue allocation is still required. |
| Workspace & model | Absolute `work_root` (`0700`, private), `model_candidates` under allowed cache roots, `model_files` mapping every required file to SHA-256, plus optional `min_free_bytes`, `vllm_version`, `extra_imports`. Cache misses belong to the authorized preparation stage; reverify remote resources in their own context. |
| `scratch_root` | Required resolved absolute path of an existing grant-covered node-local dir (prefer scheduler scratch; `/tmp` only if allowed; older profiles must bind it explicitly). Launcher creates a short `0700` per-run child for compiler temp/cache/IPC only (not weights/evidence/receipts), rejects unverified/shared mounts, and checks workspace and scratch free bytes/inodes separately (optional `scratch_min_free_bytes`, `scratch_min_free_inodes`; filesystem headroom does not prove user/scheduler quota). |
| `argv` | Starts with `{python}`; supports `{model}` and `{run}`. Isolated rank/visibility/temp/cache/IPC env vars are set before import probing and launch. `environment_checked` is **not** a readiness receipt; the collector must still verify backend, dtype, device binding, coverage, and capture semantics. |

## Private inference exchange

[Inference](inference.md#distribution-comparison) defines the comparison; `python -B -m tools.minimal_exchange --help` defines local wire-object operations.

- **Authority**: Authenticate the per-run grant digest and sender query digests over the already authorized channel; never treat a received file as its own authority.
- **Permitted transfers**: Peers receive only addressed top-100 token ID inventories; the authorized reviewer receives separate inventories, exact-union scores, tail mass, and preselected target scores. Move only explicitly allowed files over approved transport.
- **Stay local**: Native contracts, histories, full arrays, logs, and private IDs never leave the host.
- **Verification**: Keep multiple targets at one position in separate explicit sparse groups, verify coverage of **all** groups, and bind same-side repeat/exact checks as usual. This grant does not permit community sharing.
