# GitCode and AtomGit submission

Check the target checkout's current template, contribution guide and CI rules.
Use the GitCode v5 API with `GITCODE_TOKEN` supplied through the environment.
Keep the independent HMAC key `OPS_PR_VERIFIER_KEY` outside the target checkout.
Store artifacts under a private, persistent `$WORK_DIR` outside the skills tree.

## Live collision checks

```sh
python3 -I -S -B "$OPS/scripts/repo_sync.py" sync --repo cann/ops-blas \
  --fetch-pr-files --output "$WORK_DIR/sync.json"
python3 -I -S -B "$OPS/scripts/repo_sync.py" check-collision --repo cann/ops-blas \
  --sync "$WORK_DIR/sync.json" --require-pr-files --file "$FILE" --symbol "$SYMBOL" \
  --output "$WORK_DIR/collision.json"
```

Add `--issue` for an existing Issue. Refresh stale or incomplete snapshots.
Inspect the official headings at the pinned base. Provide description, linked
Issue, tests, documentation updates, type and any additional required sections
in `$WORK_DIR/sections.json`. Include `issue_title` and `issue_body` for a new
Issue. Report quantitative errors in `testing` for C5, C6, C7 and C9.

## Preflight and preview

For a cross-fork PR, use `owner:branch` as the head and `owner/repo` as the fork.
The example uses C9. Set `--cla-confirmed` only after verifying CLA status.
Use `--issue-number` to reuse an existing Issue. An offline preview cannot authorize writes.

```sh
python3 -I -S -B "$OPS/scripts/preflight_check.py" --repo "$REPO" \
  --base "$BASE" --head "$HEAD" --base-branch master --head-branch "$BRANCH" \
  --fork-repo "$FORK" --category C9 --pattern-key "$PATTERN" --target-module "$MODULE" \
  --title "$TITLE" --sections "$WORK_DIR/sections.json" --cla-confirmed \
  --sync "$WORK_DIR/sync.json" --receipt "$WORK_DIR/receipt.json" \
  --kernel-report "$WORK_DIR/kernel.json" --perf-evidence "$WORK_DIR/perf.json" \
  --output "$WORK_DIR/preflight.json"
python3 -I -S -B "$OPS/scripts/pr_lifecycle.py" submit --dry-run --repo "$REPO" \
  --head-branch "$BRANCH" --fork-repo "$FORK" --preflight "$WORK_DIR/preflight.json" \
  --receipt "$WORK_DIR/receipt.json" --sync "$WORK_DIR/sync.json" \
  --journal "$WORK_DIR/submit.json" --output "$WORK_DIR/preview.json"
```

## Authorized execution and recovery

After explicit authorization, replace `--dry-run` with `--execute` and use
`--output "$WORK_DIR/result.json"`. Keep the signed preflight, receipt, snapshot
and journal intact. Execution verifies remote branch tips via `commit.id`.
Issue creation posts to `/repos/{owner}/issues` with `repo` in the JSON body.
PR creation uses `/repos/{owner}/{repo}/pulls`, cross-fork `fork_path` and
`inner_issue_nums` as a semicolon-separated string. Verify the returned head
before accepting the `/compile` comment ID.

An exclusive POSIX lock covers the journal and its atomic replacements. Each
write is marked `pending` before transmission. Resume with the same inputs and
journal. If reconciliation cannot establish a unique remote result, inspect
the remote state manually. Never discard the journal to retry a timed-out POST.

Use `pr_lifecycle.py watch --repo cann/ops-blas --pr "$PR" --output "$WORK_DIR/watch.json"`
for read-only triage. Review nested `mergeable_state` gates, CLA, unresolved
threads and trusted CI timestamps. Missing gates or truncated comments need
manual inspection. An accepted comment alone gives no CI or merge verdict.
