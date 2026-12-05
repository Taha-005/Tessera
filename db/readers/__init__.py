"""One reader per document kind. Each module has:

- `preview(s, doc, data) -> dict`: what would be saved and every problem found; writes nothing.
- `save(s, doc, data) -> dict`: the same reading, saved in the caller's transaction (all or nothing).

`db/imports.py` picks the reader for a document's kind and runs preview / save.
"""
