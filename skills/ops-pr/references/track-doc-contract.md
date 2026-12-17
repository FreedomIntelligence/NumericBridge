# Documentation contracts and examples

Use C8 for an incorrect API contract, broken local links or a reproducible example
defect. Check return codes, alignment, strides, workspace ownership, asynchronous
behavior and architecture support against the pinned implementation. Group related
link corrections and preserve bilingual documentation where required.

For pure `.md`, `.rst` or `.txt` changes, run the static documentation gate.

```sh
python3 -I -S -B "$OPS/scripts/verify_patch.py" run --repo "$REPO" \
  --base "$BASE" --head "$HEAD" --category C8 --mode doc_only \
  --output "$WORK_DIR/receipt.json"
```

Use structured execution for compilable examples in example or sample directories.
Whitespace-only edits are rejected. Preflight checks local Markdown links against
the head tree. Verify example commands separately. Public performance claims
require the same full precision and paired timing evidence as C9. Keep reports
in `$WORK_DIR` and use read-only triage to identify unresolved review discussions.
