"""Deprecation warnings for the old import paths (#64).

The modules moved in #45; their old paths re-export the new ones until `REMOVED_IN`.
"""

from __future__ import annotations

import warnings

#: The release that removes the old import paths.
REMOVED_IN = "0.4.0"


def warn_moved(old: str, new: str, *, stacklevel: int = 3) -> None:
    """Warn that module ``old`` moved to ``new`` and goes away in `REMOVED_IN`.

    Call it from the old module's body. The default ``stacklevel`` points the
    warning at the code that imported the old module (Python skips the import
    machinery's frames).
    """
    warnings.warn(
        f"{old} is deprecated and will be removed in cellpy-connectors {REMOVED_IN}; import from {new} instead.",
        DeprecationWarning,
        stacklevel=stacklevel,
    )
