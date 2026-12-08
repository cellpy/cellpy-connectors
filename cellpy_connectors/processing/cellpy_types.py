"""Structural types for the cellpy (and pandas) objects this package uses (#63).

cellpy is not a runtime dependency (it is imported lazily, where a file is
loaded), so its classes cannot be imported for annotations. These protocols
describe only what the code actually uses; a real ``CellpyCell`` and its
pandas frames satisfy them, and so do the small fakes in the tests.

Values read out of a frame (cells, columns, rows) are pandas objects and stay
``Any``: this package converts them with `json_scalar` and never relies on
their pandas type.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class FrameLike(Protocol):
    """The part of a pandas ``DataFrame`` used here: columns, length, item access."""

    @property
    def columns(self) -> Any: ...  # noqa: ANN401 - a pandas Index (iterated, tested with ``in``)

    @property
    def index(self) -> Any: ...  # noqa: ANN401 - a pandas Index

    @property
    def empty(self) -> bool: ...

    @property
    def iloc(self) -> Any: ...  # noqa: ANN401 - pandas positional indexer

    def __len__(self) -> int: ...

    def drop(self, *, columns: list[str]) -> FrameLike: ...

    def reset_index(self, *, drop: bool = ...) -> FrameLike: ...

    def to_parquet(self, path: object, **kwargs: Any) -> object: ...

    def __getitem__(self, key: Any, /) -> Any: ...  # noqa: ANN401 - column name or mask -> pandas object

    def reindex(self, *, columns: list[str]) -> FrameLike: ...


class CellDataLike(Protocol):
    """A cell's ``data``: the summary and steps tables."""

    summary: FrameLike
    steps: FrameLike


class CellLike(Protocol):
    """A loaded cellpy cell, or a per-test slice of one (`slices._CellSlice`)."""

    @property
    def data(self) -> CellDataLike: ...


class SupportsSave(Protocol):
    """A cell that can write itself (``CellpyCell.save``)."""

    def save(self, path: Path, *, overwrite: bool = ...) -> object: ...


class SupportsAddSoc(Protocol):
    """A cell that can add state-of-charge columns (``CellpyCell.add_soc``)."""

    @property
    def data(self) -> CellDataLike: ...

    def add_soc(self, **kwargs: Any) -> object: ...


class HasExternalLinks(Protocol):
    """Where cellpy keeps a cell's links to outside records (``Data.external_links``)."""

    external_links: dict[str, object] | None


# -- the parts of pyarrow the per-test slices read (#94); pyarrow is imported lazily ------------


class ParquetStatisticsLike(Protocol):
    @property
    def has_min_max(self) -> bool: ...

    @property
    def min(self) -> int: ...

    @property
    def max(self) -> int: ...


class ParquetColumnChunkLike(Protocol):
    @property
    def statistics(self) -> ParquetStatisticsLike | None: ...


class ParquetRowGroupLike(Protocol):
    @property
    def num_rows(self) -> int: ...

    def column(self, i: int, /) -> ParquetColumnChunkLike: ...


class ParquetMetadataLike(Protocol):
    @property
    def num_row_groups(self) -> int: ...

    def row_group(self, i: int, /) -> ParquetRowGroupLike: ...


class ArrowTableLike(Protocol):
    @property
    def num_rows(self) -> int: ...

    def slice(self, offset: int = ..., /) -> ArrowTableLike: ...

    def to_pandas(self) -> FrameLike: ...


class ParquetFileLike(Protocol):
    """``pyarrow.parquet.ParquetFile``, as far as the slices use it."""

    @property
    def metadata(self) -> ParquetMetadataLike: ...

    def read_row_group(self, i: int, /, columns: list[str] | None = ...) -> ArrowTableLike: ...


class ReadingLike(Protocol):
    """One check-up reading (``cellpy.utils.readings.Reading``)."""

    @property
    def name(self) -> str: ...

    @property
    def value(self) -> float: ...

    @property
    def unit(self) -> str: ...

    @property
    def cycle(self) -> int | None: ...

    @property
    def note(self) -> str: ...
