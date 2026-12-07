# Issue #15 status

- [ ] Done

## What's done

- Captured the issue and accepted the plan (one PR: loader, `--cellpy-targets`, `read`).
- `raw_files` uses `effective_instrument_loader`, then `instrument_loader`.
- `process` accepts `--cellpy-targets` and `--cellpy-root`, writes via a same-folder partial file, and adds `raw_inputs` and `cellpy` to the JSON. The CLI does not register the `TestDataFile`.
- `read` prints summary, steps, or metadata JSON from a file or from a test's primary cellpy file.
- Docs: README, `batbase-results.md`, `this-project.md`.
- `uv run pytest`: the offline suite passes. The pec integration test and the symlink-escape test skip in this environment (no cellpy installed; directory symlinks are not permitted).

## Remaining work

- Run `/iflow-close` when this is ready to ship. The proposed version bump is 0.2.0 if the issue is labeled `publish`.
- Optional: re-run `tests/test_batbase_read.py::test_read_integration_against_pec_multiple_tests` where cellpy and `pec_multiple_tests` are installed, and note the 50-file `read` timing in the PR body.
