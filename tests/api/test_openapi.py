"""C-13, T-22: the OpenAPI document only when enabled, never Swagger or ReDoc, CORS only for exact
origins; and scripts/export_openapi.py writes a stable file and detects drift."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import export_openapi
from tests.api.conftest import Api, ApiFactory

URL = "/api/v1/openapi.json"


async def test_t22_hidden_by_default(api: Api) -> None:
    client = api.anonymous()
    for path in (URL, "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"):
        assert (await client.get(path)).status_code == 404, path


async def test_served_when_enabled_without_ui(make_api: ApiFactory) -> None:
    api = await make_api(expose_openapi=True)
    client = api.anonymous()
    r = await client.get(URL)
    assert r.status_code == 200 and "/api/v1/incidents/{incident_id}/approve" in r.json()["paths"]
    assert (await client.get("/docs")).status_code == 404 and (await client.get("/redoc")).status_code == 404


def test_errors_are_documented_as_envelopes() -> None:
    spec = export_openapi.build_spec()
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    for path, item in spec["paths"].items():
        for operation in item.values():
            schema = operation["responses"]["4XX"]["content"]["application/json"]["schema"]
            assert schema == {"$ref": "#/components/schemas/ErrorEnvelope"}, path


async def test_c13_no_cors_by_default(api: Api) -> None:
    r = await api.anonymous().get("/api/v1/health", headers={"Origin": "https://other.example"})
    assert "access-control-allow-origin" not in r.headers


async def test_c13_cors_for_exact_origins_only(make_api: ApiFactory) -> None:
    api = await make_api(cors_origins=("https://ui.example",))
    client = api.anonymous()
    good = await client.get("/api/v1/health", headers={"Origin": "https://ui.example"})
    assert good.headers["access-control-allow-origin"] == "https://ui.example"
    for origin in ("https://ui.example.evil.example", "http://ui.example", "null"):
        bad = await client.get("/api/v1/health", headers={"Origin": origin})
        assert "access-control-allow-origin" not in bad.headers, origin


def test_export_is_stable_and_check_detects_drift(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "docs" / "openapi.json"
    args = ["--out", str(out)]
    assert export_openapi.main([*args, "--check"]) == 1  # missing
    assert export_openapi.main(args) == 0
    first = out.read_bytes()
    assert b"\r" not in first and first.endswith(b"}\n")
    assert export_openapi.main(args) == 0 and out.read_bytes() == first
    assert export_openapi.main([*args, "--check"]) == 0
    spec = json.loads(first)
    spec["info"]["title"] = "changed"
    out.write_text(json.dumps(spec), encoding="utf-8")
    assert export_openapi.main([*args, "--check"]) == 1
    assert "out of date" in capsys.readouterr().err


def test_committed_document_is_current() -> None:
    assert export_openapi.main(["--check"]) == 0
