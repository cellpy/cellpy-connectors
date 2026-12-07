"""Peak RSS of ``process_test`` on one PEC export: whole-file read vs ``chunk_rows``.

    uv run python .issueflows/00-tools/chunk_rss_probe.py EXPORT.csv
    uv run python .issueflows/00-tools/chunk_rss_probe.py SMALL.csv --repeat 3300

``--repeat N`` writes a synthetic export with the data rows of ``EXPORT.csv``
``N`` times (cycle numbers continuing). Each workload runs in its own
interpreter with its own ``CELLPY_CONNECTORS_*`` settings and prints one JSON
line. On a worker host run it as the worker's user from cellpy's venv.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

WORKLOADS = {
    "whole_file_stream": {"CELLPY_CONNECTORS_CHUNK_ROWS": "off", "CELLPY_CONNECTORS_STREAM_MIN_MIB": "0"},
    "chunked_default": {"CELLPY_CONNECTORS_CHUNK_MIN_MIB": "0"},
    "chunked_default_core": {"CELLPY_CONNECTORS_CHUNK_MIN_MIB": "0", "CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS": "none"},
    "chunked_50000": {"CELLPY_CONNECTORS_CHUNK_MIN_MIB": "0", "CELLPY_CONNECTORS_CHUNK_ROWS": "50000"},
}

SCRIPT = """
import json, resource, time, warnings
warnings.simplefilter("ignore")
import logging; logging.disable(logging.CRITICAL)
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.memory import MemoryPolicy
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test

class Client:
    def get(self, endpoint, **params):
        return {{"id": 1, "files": [{{"uri": {raw!r}, "kind": "raw", "order": 0, "instrument_loader": "pec_csv"}}]}}
    def post(self, endpoint, payload):
        return {{}}

t0 = time.time()
result = process_test(
    BatBaseProcessingSource(Client()),
    DefaultCellpyBackend(),
    1,
    target=CellpyTargetSpec(target={target!r}),
    settings=ProcessSettings(memory=MemoryPolicy.from_env()),
)
print(json.dumps({{
    "ok": result.ok, "error": result.error, "seconds": round(time.time() - t0, 1),
    "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
    "estimated_peak_rss_mib": result.estimated_peak_rss_mib, "ingest": result.ingest.as_dict() if result.ingest else None,
}}))
"""


def repeated(src: Path, dst: Path, times: int) -> Path:
    """``src`` with its data rows written ``times`` times, cycle numbers continuing."""
    with open(src, encoding="utf-8", errors="replace") as fh:
        lines = list(fh)
    header = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))
    cycle = lines[header].split(",").index("Cycle")
    body = [line.split(",") for line in lines[header + 1 :] if line.strip(", \r\n")]
    last = max(int(cells[cycle]) for cells in body)
    with open(dst, "w", encoding="utf-8") as out:
        out.writelines(lines[: header + 1])
        for copy in range(times):
            shift = copy * (last + 1)
            for cells in body:
                row = list(cells)
                row[cycle] = str(int(row[cycle]) + shift)
                out.write(",".join(row))
    return dst


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path, help="PEC CSV export")
    parser.add_argument("--repeat", type=int, default=1, help="write a synthetic export N times as long")
    parser.add_argument("--only", nargs="*", choices=sorted(WORKLOADS), help="run only these workloads")
    parser.add_argument("--tmp", type=Path, default=None, help="scratch folder (default: system temp)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.tmp) as tmp:
        raw = args.file.resolve()
        if args.repeat > 1:
            raw = repeated(raw, Path(tmp) / f"{raw.stem}_x{args.repeat}.csv", args.repeat)
        size = raw.stat().st_size / 2**20
        print(f"{raw.name}: {size:.0f} MiB", flush=True)
        for name, extra in WORKLOADS.items():
            if args.only and name not in args.only:
                continue
            target = Path(tmp) / f"{name}.cellpy"
            env = {k: v for k, v in os.environ.items() if not k.startswith("CELLPY_CONNECTORS_")}
            env.update(extra)
            proc = subprocess.run(
                [sys.executable, "-c", SCRIPT.format(raw=str(raw), target=str(target))],
                capture_output=True,
                text=True,
                env=env,
            )
            if proc.returncode:
                print(name, "FAILED", proc.stderr.strip().splitlines()[-1:], flush=True)
                continue
            found = json.loads(proc.stdout.strip().splitlines()[-1])
            found["x_file"] = round(found["peak_rss_mib"] / size, 2)
            found["out_mib"] = round(target.stat().st_size / 2**20, 1) if target.exists() else None
            print(name, json.dumps(found), flush=True)


if __name__ == "__main__":
    main()
