# Issue #108: Skip raw files with no data rows in multi-file / cell-level builds instead of aborting

URL: https://github.com/cellpy/cellpy-connectors/issues/108
Labels: 

## Problem

A multi-file or cell-level `batbase process` run (`--cellpy-targets` with `mode: create | rebuild | append`) fails as a whole when **one** of the raw files has no data rows.

Seen with cellpy 2.2.1 and cellpy-connectors 0.4.1 on BatBase production: a cell-level rebuild of a commercial cell from 48 PEC CSV files. One file was a test that was started but never logged anything. It has the full PEC header block (~48 lines, about 2 KB) and the column header line `Test,Cell,Rack,…`, but no data rows. The run failed after 20 seconds with:

```
OSError: Could not read any data from …/pec01/Test19997.csv. Aborting.
```

The error is raised by cellpy (`cellpy/readers/cellreader.py`, both the normal and the streaming raw path: `if new_data is None or not new_data.has_data: raise IOError(...)`). Connectors lets it end the test's process, so the other 47 files (2.4 GiB) aren't processed either. Once the empty file's raw record was removed on the BatBase side, the same cell processed fine: 47 files, 3465 cycles.

Removing the record only works around it. BatBase's raw scan registers the file again on its next run, the cell then turns stale, and every nightly re-process fails on it again.

## Proposal

When building or appending from several raw files, **skip a raw file that yields no data**. Don't abort:

- Catch the "no data" case per file (`new_data is None` or `not new_data.has_data`; best as a distinct exception type from cellpy, not by matching the `IOError` text) in the create / rebuild / append loops.
- Log a warning, and report the skipped file in the process result (for example `skipped_raw: [{uri, reason: "no data rows"}]`), so BatBase can show it on the run's status lines.
- Keep the skipped file in the manifest that BatBase stores. Otherwise every later run plans a rebuild for it. If it gains data later, its size and mtime change and the normal rebuild or append logic picks it up.
- Fail as today when **every** file is empty, or for a single-file test, so a broken loader or format still shows up as an error.
- Leave other read errors (parse errors, a missing file, a wrong loader) fatal. This is only about files that parse but contain no rows.

## Done when

- [ ] A cell-level create, rebuild and append with one header-only PEC CSV among valid ones succeeds, writes the `.cellpy` from the valid files, and reports the skipped file.
- [ ] A run where every raw file is empty still fails with a clear error.
- [ ] A test fixture: a header-only PEC CSV (copy the header block of a real export and drop the data rows).

