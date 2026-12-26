"""BatBase as a `ProcessingSource` for the cellpy pipeline (`process_test`).

The results half of Epic M stage M3 (jepegit/cellpy#783). The metadata half,
``SupportsMetadataPush.register``, is a different thing: it would push a
cell's description, while this posts numbers measured in one test.

The pipeline itself is connector-neutral (`cellpy_connectors.processing.pipeline`).
BatBase supplies:

- **The test** (`BatBaseProcessingSource.describe_test`): GET
  ``api/test-experiment/<id>/``. Its ``files`` list (``TestDataFile``) says
  where the raw files are and which cellpy loader reads them
  (``effective_instrument_loader``, else ``instrument_loader``); its device /
  ``specific_basis`` / ``cellpy_meta`` give the cell metadata (`cell_metadata`).
- **The readings** (`reading_extract`): ``checkup_readings`` with BatBase's
  ``--reading-names`` rules or rated names (`cellpy_connectors.batbase.reading_names`)
  and the ``ReadingOptions`` knobs.
- **The post** (`BatBaseProcessingSource.post_readings`): POST
  ``api/test-observation/bulk/`` with a ``source`` (default ``cellpy-checkup``).
  BatBase keeps one reading per (test, name, source), so processing again
  updates. ``batbase extract`` returns readings JSON without an API post.

Cell-level targets and ``readings_tests`` come from the worker's
``--cellpy-targets`` (`cellpy_connectors.batbase.formats`). Reading
``.cellpy`` files back is `cellpy_connectors.processing.read`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol

from cellpy_connectors.batbase.formats import (
    BULK_ENDPOINT,
    DEFAULT_SOURCE,
    RPT_BULK_ENDPOINT,
    raw_files,
    readings_payload,
)
from cellpy_connectors.batbase.metadata import cell_metadata
from cellpy_connectors.client import JsonValue
from cellpy_connectors.processing.cellpy_types import ReadingLike
from cellpy_connectors.processing.cycle_times import CycleTimes
from cellpy_connectors.processing.pipeline import ProcessResult, RptHook, TestJob, process_test
from cellpy_connectors.processing.readings import ReadingOptions, bound_extract

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.batbase.reading_names import ReadingNames

__all__ = ["BatBaseProcessingSource", "ProcessResult", "process_test", "reading_extract", "rpt_hook"]

#: Appended to the pipeline's "has no raw files" error.
RAW_FILES_HINT = " in BatBase (add them under Data files)"


class BatBaseApi(Protocol):
    """What processing needs from BatBase: ``get`` and ``post`` (a `BatBaseClient`, or a test's fake)."""

    def get(self, endpoint: str, **params: Any) -> JsonValue: ...

    def post(self, endpoint: str, payload: JsonValue) -> JsonValue: ...


class BatBaseProcessingSource:
    """BatBase tests in, check-up readings out (`ProcessingSource`).

    ``client`` is a `BatBaseClient` (or anything with its ``get`` / ``post``);
    ``label`` is the ``source`` the readings are posted under.
    """

    def __init__(self, client: BatBaseApi, *, label: str = DEFAULT_SOURCE) -> None:
        self.client = client
        self.label = label

    def describe_test(self, test_id: int) -> TestJob:
        row = self.client.get(f"test-experiment/{test_id}")
        metadata = cell_metadata(row)
        uris, loader = raw_files(row)
        return TestJob(
            test_id=test_id,
            uris=tuple(uris),
            loader=loader,
            metadata=metadata,
            raw_files_hint=RAW_FILES_HINT,
            loader_field="instrument_loader",
        )

    def readings_payload(self, test_id: int, readings: Sequence[ReadingLike]) -> list[dict[str, Any]]:
        return readings_payload(test_id, readings)

    def post_readings(self, test_id: int, payload: list[dict[str, Any]]) -> JsonValue:
        return self.client.post(BULK_ENDPOINT, {"source": self.label, "readings": payload})

    def post_rpt(self, test_id: int, payload: dict[str, Any]) -> JsonValue:
        """POST the cell's RPT blocks; BatBase replaces the cell's (or this test's) rows."""
        return self.client.post(RPT_BULK_ENDPOINT, {"test": test_id, **payload})


def rpt_hook(recipes: Sequence[dict[str, Any]] | None) -> RptHook | None:
    """The pipeline's ``rpt`` for one test's ``--rpt-recipes`` list (None: post check-up readings)."""
    if not recipes:
        return None
    from cellpy_connectors.processing.rpt import rpt_payload

    def hook(
        cell: Any,  # noqa: ANN401 - a CellpyCell
        readings_tests: Any,  # noqa: ANN401 - {test id: raw URIs} or None
        path_map: list[tuple[str, str]],
        times: CycleTimes,
    ) -> dict[str, Any]:
        return rpt_payload(cell, recipes, readings_tests=readings_tests, path_map=path_map, times=times)

    return hook


def reading_extract(
    reading_names: ReadingNames | None,
    test_id: int,
    options: ReadingOptions,
) -> Callable[[Any], Any]:
    """The pipeline's ``extract`` for one test: its reading-name rules, or the shared name list."""
    from cellpy_connectors.batbase.reading_names import rules_for_test

    rules, names = rules_for_test(reading_names, test_id)
    return bound_extract(rules=rules, names=names, options=options)
