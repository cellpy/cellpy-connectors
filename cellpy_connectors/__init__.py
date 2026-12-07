"""Pluggable connectors for cellpy."""

from importlib.metadata import version

# Single source: ``[project] version`` in pyproject.toml.
__version__ = version("cellpy-connectors")
