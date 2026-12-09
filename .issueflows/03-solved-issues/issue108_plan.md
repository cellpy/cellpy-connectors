# Plan — Issue #108: Skip raw files with no data rows in multi-file / cell-level builds

## What reading the code found (main 923b9bc, cellpy 2.2.1)

- **Reproduced.** A header-only PEC CSV (the 45-line header block plus the column line of `tests/data/pec_multiple_tests/Test25195.csv`, no data rows; 1.9 KB) raises builtin `OSError: Could not read any data from <path>. Aborting.` It fails standalone (`cellpy.get`) and in `build_cellpy_file` whether it is first or later in the list.
- **The error is raised inside cellpy's own per-file loop:**
  - `cellreader.py` 1683 / 1687 (`from_raw`: "Loader returned None" / "Could not read any data") and 2572 (`_continuation_raw`);
  - `streaming.build_cellpy_file` loads `files[0]` and folds `files[1:]` itself;
  - `append_to_cellpy_file` does the same for new files.

  So connectors cannot catch it per file around one cellpy call.
- **The error is builtin `OSError`, not a cellpy exception class.** `cellpy.exceptions` has an `IOError` / `NoDataFound`, but `cellreader` raises the builtin. Telling "no data rows" apart from other read errors therefore needs cellpy's message text, as long as cellpy has no dedicated exception.
- **The child-process path:** `run_in_child` re-raises the child's exception with its type and message, so the check works there too.

## Approach (see Q1)

1. **Probe, then build.**
   - In `processing/ingest.py` `stream_ingest`, before a build or append with more than one raw file, each raw file at or under `EMPTY_PROBE_MAX_BYTES` (1 MiB; a PEC header block is ~2 KB) is loaded on its own with the backend's loader.
   - A file whose load raises cellpy's "no data" error is **skipped**. Every other file, and every other error, goes to the build unchanged, so a parse error, missing file or wrong loader stays fatal as today.
   - Files above the threshold are never probed, so large raw data is not read twice.
2. **One place knows cellpy's wording:** `processing/files.py` `is_no_data_error(exc)` matches the two messages above on `OSError`. A test runs the real cellpy on the header-only fixture, so a change in cellpy's wording fails that test instead of silently disabling the skip. (A typed exception in cellpy would replace the text match; that is cellpy work, see below.)
3. **Report.**
   - `ProcessResult` gets `skipped_raw: [{"uri": …, "reason": "no data rows"}]` (see Q2).
   - A warning is logged per skipped file.
   - `raw_inputs`, the manifest BatBase stores, still lists the skipped file with its size and mtime. A later run therefore plans no rebuild for it, and when the file gains data its stamp changes and the normal rebuild / append picks it up.
4. **Still fails:**
   - when every raw file is empty: `ProcessingError("no raw file has data rows: <names>")`;
   - for a single-file test (loaded in memory; no probe), with today's cellpy error;
   - for an empty file above the threshold (not probed), with today's error.
5. **Companion tests (`readings_tests`):** a companion whose only raw file was skipped gets no slice. That is today's "none of its raw files matched" per-companion error; the owner and the other companions are unaffected. Documented in the design doc.

## Tests

- **Fixture:** `tests/data/pec_header_only/Test99999.csv`, made from `Test25195.csv`'s header block and column line with the data rows dropped, as the issue asks.
- **Real cellpy** (skipped without cellpy), in `tests/test_streaming_ingest.py`:
  - cell-level create, rebuild and append, each with the header-only file among the three PEC files, succeed. The `.cellpy` equals the one built from the valid files, `skipped_raw` names the empty file, and `raw_inputs` still lists it.
  - every file empty → the clear `ProcessingError`;
  - a single header-only file → today's error.
- **Fake backend:** the probe threshold (a large file is not probed), other probe errors are not swallowed, the run-in-child path, and `is_no_data_error` against cellpy's two messages and a different `OSError`.
- `json_contract.txt`: deliberately updated for the new key (Q2), and nothing else changes.

## Docs

- `batbase-results.md`: a row "Empty raw files (#108)".
- README: the "raw files" note.
- Changelog trailer.

## Open questions

1. **Approach: probe small files first (recommended).** It is cheap, needs no retry, and leaves large data untouched.
   - Alternative (b): run the build, and on a "no data" error drop that file and build again. It is generic, but an empty file late in the list costs a nearly full extra build (the reported cell: 2.4 GiB).
   - Either way the "no data" case is recognised by cellpy's message text until cellpy raises a dedicated exception. I would file that as a cellpy issue (jepegit/cellpy): a typed exception such as `NoDataFound` / `EmptyRawFile` for both raise sites, and possibly a `skip_empty=True` option in `build_cellpy_file` / `append_to_cellpy_file`. This session cannot reach that repository, so you would file it, or tell me to draft the text.
2. **`skipped_raw` in the JSON: always present, `[]` when nothing was skipped (recommended).** This matches `cellpy` / `soc`, which are always present, but it adds the key to every line of `json_contract.txt` (a reviewed, additive golden change). The alternative is to add the key only when a file was skipped, which leaves the golden file as it is but makes the schema vary.
3. **The probe threshold: 1 MiB (recommended), as a constant.** The alternative is a setting (`CELLPY_CONNECTORS_EMPTY_PROBE_MAX_MIB`). Arbin `.res` files are Access databases, so an empty one may be larger than a PEC header.
