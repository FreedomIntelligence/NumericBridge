# Acquire a pinned public Hugging Face model

Acquire weights independently on each authorized runner. Always check approved local caches for an already verified snapshot first. When downloading, use a private case directory and the exact `repo_id` + full Git revision from the request—reuse verified files/partials for that revision and **never** substitute a moving branch or another model.

## 1. Source priority & fallback rules

1. Try official `https://huggingface.co` first.
2. For a **public, ungated** model hitting DNS/connectivity errors, timeouts, or temporary gateway failures, fall back to an allowed reachable mirror (`https://hf-mirror.com` or [ModelScope](https://modelscope.cn/)). No second confirmation is needed when public download and that source are already authorized.
3. **Never fall back** on official-only restrictions, auth/access denials, or gated models.
4. **Never** alter shared proxy/DNS/tool config, disable TLS verification, or send tokens to fallback sources.

## 2. Per-command mirror download (Hugging Face CLI)

Use a private case cache and strip all tokens (`hf download` requires `huggingface_hub >= 0.34`; older images use `huggingface-cli download`):

```sh
env -u HF_TOKEN -u HUGGING_FACE_HUB_TOKEN -u HF_TOKEN_PATH \
  HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HOME="$CASE_DIR/hf-cache" \
  HF_ENDPOINT=https://hf-mirror.com \
  hf download "$MODEL_REPO" --revision "$MODEL_REVISION" --local-dir "$MODEL_DIR"
```

## 3. ModelScope mapping rules

- Use a known publisher mapping and an explicit ModelScope repo + snapshot revision (without auth, downloading only required files into the private case directory).
- Do **not** pass a Hugging Face commit SHA as a ModelScope revision unless that exact mapping is verified, and **never** pick "latest" or a name-matched variant.

## 4. Mandatory verification before loading

1. Verify every required file against the trusted **official** pinned manifest:
   - Weights: Git LFS SHA-256 and byte size.
   - Config, tokenizer, index files: official Git blob identity or trusted content hashes.
   - ModelScope snapshots are eligible **only** on byte-for-byte match with the requested Hugging Face revision. (Fallback metadata is never an independent checksum source; an already verified official manifest may be reused.)
2. On unobtainable official metadata, hash mismatch, or all sources unavailable: stop that side, retain verified work, record the specific blocker, and continue independent work.
3. Record actual source, source revision, requested revision, and verified file coverage in the side's setup/readiness receipt or model manifest (outside the strict `environment_receipt.py` schema). **Never** load unverified files or auto-enable remote code from a fallback source.
