# Issue #18: BatBase stage 6: read --files JSON map and row-oriented JSON

Source: https://github.com/cellpy/cellpy-connectors/issues/18

## Original issue text

BatBase's cellpy worker runs:

```text
cellpy connectors batbase read --what <summary|steps|meta> --files <json> \
    [--columns a,b,…] [--cycles SPEC] --json
```

`--files` is a JSON object `{ "<test_id>": "<absolute local .cellpy path>" }`.
The worker sends no API token. It needs one JSON object per line, with string
`columns`, a `units` object, list-of-lists `rows`, and an integer `test_id`.
The `read` command shipped in #16 used `--file` / test ids and a
column-oriented payload (`columns` as objects, `data` as a map, `rows` as a
count).

The GitHub issue is the spec: vocabulary, error table, limits, and acceptance
checks. Decisions made while building are in
`.issueflows/04-designs-and-guides/batbase-results.md`.
