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
