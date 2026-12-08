"""Fakes shared by the ``read`` tests: frames, cells, a BatBase client (moved from test_batbase_read.py, #94)."""

from __future__ import annotations


class Frame:
    def __init__(self, columns: dict[str, list]):
        self._columns = columns
        self.columns = list(columns)
        self._n = len(next(iter(columns.values()))) if columns else 0
        self.index = list(range(self._n))

    def __getitem__(self, key):
        return self._columns[key]

    def __len__(self):
        return self._n


class Units:
    charge = "mAh"
    specific_gravimetric = "g"
    specific_areal = "cm**2"
    mass = "mg"
    area = "cm**2"
    nominal_capacity = "mAh"


class FileId:
    def __init__(self, name):
        self.name = name


class Data:
    def __init__(self, summary=None, steps=None, mass=12.0, area=1.54):
        self.summary = summary
        self.steps = steps
        self.mass = mass
        self.active_electrode_area = area
        self.nom_cap = 3000.0
        self.raw_data_files = [FileId("Test1.csv")]


class Cell:
    def __init__(self, summary=None, steps=None, mass=12.0, area=1.54):
        self.data = Data(summary, steps, mass, area)
        self.cellpy_units = Units()
        self.cell_name = "LG839"
        self.tester = "pec_csv"


def _summary():
    return Frame(
        {
            "cycle_index": [1, 2, 3, 5],
            "discharge_capacity_absolute": [10.0, float("nan"), 8.0, 0.0],
            "charge_capacity_absolute": [11.0, 10.0, 9.0, 1.0],
            "coulombic_efficiency": [90.0, 99.0, 98.0, 50.0],
            "discharge_capacity_gravimetric": [100.0, 90.0, 80.0, 0.0],
            "date_time": ["2026-01-01T00:00:00", "2026-01-02T00:00:00", "2026-01-03T00:00:00", "2026-01-05T00:00:00"],
        }
    )


class FakeClient:
    def __init__(self, rows, fail=None):
        self.rows = rows
        self.fail = fail
        self.posted = []
        self.writes = []

    def get(self, endpoint, **params):
        if self.fail:
            raise self.fail
        test_id = int(endpoint.rstrip("/").rsplit("/", 1)[-1])
        return self.rows[test_id]

    def post(self, endpoint, payload):
        self.posted.append((endpoint, payload))
        return {}

    def put(self, endpoint, payload):
        self.writes.append(("put", endpoint))

    def patch(self, endpoint, payload):
        self.writes.append(("patch", endpoint))


def _patch_load(monkeypatch, cell):
    import cellpy_connectors.processing.read as results

    original = results.read_cellpy

    def wrapped(*args, **kwargs):
        kwargs["load"] = lambda path: cell
        return original(*args, **kwargs)

    monkeypatch.setattr(results, "read_cellpy", wrapped)
