# Status — Issue #72: One helper for rewriting a member of a .cellpy zip

- [x] Done

Plan accepted with its recommendations: a missing member is an error; the helper is `processing.files.replace_zip_member(..., tag=)`. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #72`).

## What's done

- **`processing.files.replace_zip_member(path, member, new_content, *, tag)`:**
  - rewrites one member from its old bytes;
  - copies every other member byte for byte with its own `ZipInfo` (name, date, compression);
  - replaces the file atomically, after closing the source, which Windows needs.
  - A missing member raises `ProcessingError` ("… has no meta.json; not a v9 .cellpy file?"). Any failure leaves the file unchanged, with no `.<stem>.<tag>` temporary file.
- **`default_stamp`** (`tag="meta"`) and **`soc.default_add_soc_file`** (`tag="soc"`) use it, so the temporary names are unchanged. `soc.py` no longer imports `os` / `shutil` / `zipfile`. The copy loop now exists once.
- **Behaviour for broken files:**
  - a stamp on a file without `meta.json` now fails the test with that error; it used to quietly skip;
  - SoC on a file without `summary.parquet` reports `added: false` with the reason; it used to give a false `added: true`.
- **`tests/test_files.py` (new, 6 tests, no cellpy):**
  - the member is replaced from its old bytes;
  - the other members keep their bytes, date, compression and order;
  - a failure leaves the original and no temporary file;
  - a missing member is reported;
  - the stamp without `meta.json` is reported, and the stamp rewrites only `meta.json`.
- **Test registry:** rows for the new tests.

## Verification

- `uv run pytest`: 511 passed, 3 skipped, 0 warnings (505 + 6). The real-file stamp (`test_cell_metadata.py`) and streamed SoC (`test_streaming_ingest.py`) tests pass.
- ruff and mypy are clean. `json_contract.txt` and `read_contract.txt` are unchanged. No CLI code changed.

## Remaining work

- None for #72. Open from the re-score: #71 (CLI), #74 (readings / parsers), #75 (0.4.0 removal).
