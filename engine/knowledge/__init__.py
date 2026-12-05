"""The Engine Knowledge System (decision D15).

The engine's permanent memory of itself: an index of every plugin
and its purpose, every UI component and design token, every API endpoint,
every database table and relationship, the dependencies between plugins,
the locked decisions, the tests, and where every file lives. It is rebuilt
from source - never hand-edited - so it can never drift from the truth.

Public surface:
    build_index(root)        the full index
    retrieve(index, query)   ONLY the entries relevant to a task (D15)
    context_pack(index, q)   that slice as plain text for an external AI
    write_bundle(index, p)   persist it as a JSON knowledge bundle
"""
from .index import (build_index, decision_index, endpoint_index,
                    feature_index, file_map, schema_index, test_index,
                    ui_index, write_bundle)
from .retrieve import context_pack, retrieve

__all__ = ["build_index", "decision_index", "endpoint_index",
           "feature_index", "file_map", "schema_index", "test_index",
           "ui_index", "write_bundle", "context_pack", "retrieve"]
