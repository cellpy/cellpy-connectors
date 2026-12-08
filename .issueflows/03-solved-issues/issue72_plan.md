# Plan — Issue #72: One helper for rewriting a member of a .cellpy zip

## Goal

The "copy a v9 `.cellpy` zip, replace one member, swap it in atomically" loop exists once, with its own tests. Today it is in two places:

- `processing/files.py` `default_stamp`: replaces `meta.json`, using the temporary file `.<stem>.meta.cellpy`;
- `processing/soc.py` `default_add_soc_file`: replaces `summary.parquet`, using `.<stem>.soc.cellpy`.

Both reuse each member's `ZipInfo`, so names, dates and compression are kept, and copy the rest in 1 MiB chunks with `force_zip64=True`.

## Found while reading

Neither copy notices when the member is **missing**:

- `default_stamp` then writes the file unchanged and reports nothing, so the cell is quietly not stamped;
- `default_add_soc_file` returns as if it had succeeded, so the result's `soc` says `added: true` although no SoC columns were written.

The pipeline already handles errors from both:

- an error from `add_soc_file` becomes `soc: {added: false, reason: "…"}` (`add_soc_columns`, "SoC is skipped, never failed");
- an error from `stamp` fails that test with the error in its result.

So a helper that raises on a missing member gives a correct report through paths that already exist (see Q1).

## Approach

### 1. The helper (`processing/files.py`)

```python
def replace_zip_member(path: Path, member: str, new_content: Callable[[bytes], bytes | str], *, tag: str) -> None:
    """Rewrite ``member`` of the zip at ``path`` from its current bytes; replace ``path`` atomically.

    Every other member is copied byte for byte with its own ZipInfo (name, date,
    compression). A failure, including a missing ``member`` (ProcessingError),
    leaves ``path`` as it was and no temporary file (``.<stem>.<tag><suffix>``).
    """
```

- It checks that the member exists before creating the temporary file.
- `tag` keeps today's temporary names (`meta`, `soc`). The issue's name was `suffix`; `tag` avoids confusion with `Path.suffix`.

### 2. Callers

- **`default_stamp`:** `replace_zip_member(path, V9_META_JSON, stamp_json, tag="meta")`. Here `stamp_json` loads the JSON, applies `stamp_meta_document` and dumps it with `indent=2`, as today.
- **`default_add_soc_file`:** `replace_zip_member(path, V9_SUMMARY_PARQUET, lambda _old: summary, tag="soc")`.
- `soc.py` drops its `os`, `shutil` and `zipfile` imports. `files.py` already imports them, and `soc` → `files` creates no cycle.

### 3. Tests: `tests/test_files.py` (new, no cellpy needed)

They use small zips built in the test, with one STORED and one DEFLATED member.

- The member is replaced, and `new_content` receives its old bytes.
- Every other member keeps its bytes, name, date and `compress_type`, in the same order.
- `new_content` raising leaves the original file byte-identical, with no temporary file in the folder.
- A missing member raises `ProcessingError`, naming the file and the member. The file is unchanged and no temporary file is left.
- `default_stamp` on a zip without `meta.json` raises `ProcessingError`; today it is silent.

The real-file paths stay covered by the existing tests: the stamp tests in `test_cell_metadata.py` and SoC on a streamed file in `test_streaming_ingest.py`.

## Checks

- The copy loop exists once (`grep copyfileobj` in `processing/`).
- `json_contract.txt` and `read_contract.txt` are unchanged, and `--help` is identical.
- ruff, mypy and pytest pass, with 0 warnings.

## Open questions

1. **A missing member is an error (recommended):**
   - a stamp then fails the test with "… has no meta.json" instead of quietly not stamping;
   - SoC then reports `added: false` with that reason instead of a false `added: true`.

   A real v9 `.cellpy` always has both members, so this only changes the result for a broken file. The alternative is to keep today's silence, which contradicts the issue's "a missing member is reported".
2. **Name and place: `processing.files.replace_zip_member` with `tag=` (recommended)**, next to the other `.cellpy` file operations.
