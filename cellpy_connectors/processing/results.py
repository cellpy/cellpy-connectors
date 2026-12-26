"""What happened to one test: the `ProcessResult` of `process_test` (#96).

Its ``as_dict`` is the per-test JSON of ``process --json``
(``tests/data/json_contract.txt``). Moved out of
`cellpy_connectors.processing.pipeline`, which still exports it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from cellpy_connectors.processing.files import CellpyWriteInfo
from cellpy_connectors.processing.ingest import IngestInfo
from cellpy_connectors.processing.soc import SocReport


@dataclass
class ProcessResult:
    """What happened to one test."""

    test_id: int
    files: list[str] = field(default_factory=list)
    loader: str | None = None
    readings: list[dict[str, Any]] = field(default_factory=list)
    answer: Any = None
    error: str | None = None
    raw_inputs: list[dict[str, Any]] = field(default_factory=list)
    skipped_raw: list[dict[str, str]] = field(default_factory=list)
    cellpy: CellpyWriteInfo | None = None
    companion_results: list[ProcessResult] = field(default_factory=list)
    largest_raw_mib: float | None = None
    total_raw_mib: float | None = None
    estimated_peak_rss_mib: float | None = None
    ingest: IngestInfo | None = None
    soc: SocReport | None = None
    rpt: dict[str, Any] | None = None
    counter_resets: list[dict[str, Any]] | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def has_rpt_blocks(self) -> bool:
        """At least one RPT block was found, so the blocks are posted instead of check-up readings."""
        return bool(self.rpt and self.rpt.get("blocks"))

    def as_dict(self) -> dict[str, Any]:
        """The per-test JSON.

        ``rpt`` (the posted RPT blocks) only when RPT results were asked for;
        ``counter_resets`` only when counter rules were given.
        """
        payload = {
            "test_id": self.test_id,
            "ok": self.ok,
            "files": self.files,
            "loader": self.loader,
            "readings": self.readings,
            "answer": self.answer,
            "error": self.error,
            "raw_inputs": self.raw_inputs,
            "skipped_raw": self.skipped_raw,
            "cellpy": self.cellpy.as_dict() if self.cellpy is not None else None,
            "largest_raw_mib": self.largest_raw_mib,
            "total_raw_mib": self.total_raw_mib,
            "estimated_peak_rss_mib": self.estimated_peak_rss_mib,
            "ingest": self.ingest.as_dict() if self.ingest is not None else None,
            "soc": self.soc.as_dict() if self.soc is not None else None,
        }
        if self.rpt is not None:
            payload["rpt"] = self.rpt
        if self.counter_resets is not None:
            payload["counter_resets"] = self.counter_resets
        return payload
