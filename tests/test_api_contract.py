"""The frontend's types (frontend/src/api/schema.d.ts) are generated from the API's OpenAPI schema
(`npm run generate:api`). If the API changes and nobody regenerates them, the frontend compiles against a contract
that no longer exists. This test fails, naming what drifted: every endpoint and every request/response model of the
API, with its field names, must be in the generated file, and nothing removed from the API may linger there."""

from __future__ import annotations

import re
from pathlib import Path

from api.main import create_app

SCHEMA_TS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "api" / "schema.d.ts"
REGENERATE = "run the backend, then `npm run generate:api` in frontend/"


def generated() -> tuple[set[str], dict[str, set[str]]]:
    ts = SCHEMA_TS.read_text(encoding="utf-8")
    paths = set(re.findall(r'^    "(/[^"]*)": \{', ts, re.M))
    body = ts[ts.index("    schemas: {"):]
    models = {m.group(1): set(re.findall(r'^            "?([A-Za-z0-9_]+)"?\??:', m.group(2), re.M))
              for m in re.finditer(r"^        ([A-Za-z0-9_]+): \{\n(.*?)^        \};?$", body, re.M | re.S)}
    return paths, models


def test_the_frontend_types_match_the_api():
    spec = create_app().openapi()
    paths, models = generated()
    api_models = {n: set((s.get("properties") or {}).keys()) for n, s in spec["components"]["schemas"].items()}

    assert not set(spec["paths"]) - paths, f"endpoints missing from schema.d.ts: {REGENERATE}"
    assert not paths - set(spec["paths"]), f"schema.d.ts has endpoints the API removed: {REGENERATE}"
    assert not set(api_models) - set(models), f"models missing from schema.d.ts: {REGENERATE}"
    drift = {n: (sorted(f - models[n]), sorted(models[n] - f)) for n, f in api_models.items() if f != models[n]}
    assert not drift, f"fields differ (API only, frontend only): {drift}; {REGENERATE}"
