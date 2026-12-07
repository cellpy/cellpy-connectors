"""Connector-neutral cellpy processing.

Path mapping, memory policy, ingest, state of charge, checkup readings and
reading ``.cellpy`` files back. Nothing here knows a connector's API or data
formats: this package must not import `cellpy_connectors.batbase` (checked by
``tests/test_layers.py``). A connector maps its own records to these inputs;
see `cellpy_connectors.batbase.processing` for BatBase.
"""
