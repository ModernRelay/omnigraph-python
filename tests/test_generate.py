"""The generator reads the HTTP contract from the spec, not the release number."""

from __future__ import annotations

import io
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import generate
import sync_spec


@pytest.mark.parametrize("ref", [None, "ab" * 20])
def test_spec_sync_ci_and_release_use_the_same_pin(
    ref: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = {"server-version": "0.18.2"}
    if ref is not None:
        config["server-ref"] = ref
    monkeypatch.setattr(generate, "_pyproject", lambda: {"tool": {"omnigraph": config}})
    spec = tmp_path / "openapi.json"
    monkeypatch.setattr(sync_spec, "SPEC", spec)
    sync_spec.main(["--print-pin"])
    assert capsys.readouterr().out == f"version=0.18.2\nref={ref or ''}\n"
    if ref is not None:
        with pytest.raises(SystemExit, match="Cannot publish with server-ref"):
            sync_spec.main(["--check-release"])
    else:
        sync_spec.main(["--check-release"])

    data = b'{"info":{"version":"0.18.2"}}'

    def fetch(url: str, timeout: int) -> io.BytesIO:
        assert url == (
            "https://raw.githubusercontent.com/ModernRelay/omnigraph/"
            f"{ref or 'v0.18.2'}/openapi.json"
        )
        return io.BytesIO(data)

    monkeypatch.setattr(urllib.request, "urlopen", fetch)
    sync_spec.main([])
    assert spec.read_bytes() == data
    data = b'{"info":{"version":"0.18.1"}}'
    with pytest.raises(SystemExit, match="server-version"):
        sync_spec.main([])
    assert json.loads(spec.read_bytes())["info"]["version"] == "0.18.2"


@pytest.mark.parametrize(
    "ref", ["", "main", "v0.18.2", "123abcd", "a" * 41, "F" * 40, "a" * 40 + "\n", 123]
)
def test_invalid_server_ref_cannot_select_a_release(
    ref: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = {"server-version": "0.18.2", "server-ref": ref}
    monkeypatch.setattr(generate, "_pyproject", lambda: {"tool": {"omnigraph": config}})
    with pytest.raises(SystemExit, match="server-ref"):
        sync_spec.main(["--print-pin"])


def _op(*values: str) -> dict[str, Any]:
    return {
        "parameters": [
            {"name": "graph_id", "in": "path", "schema": {"type": "string"}},
            {
                "name": "Omnigraph-Http-Api",
                "in": "header",
                "schema": {"type": "string", "enum": list(values)},
            },
        ]
    }


def test_contract_is_the_header_enum_not_the_release() -> None:
    spec = {
        "info": {"version": "0.16.0"},
        "paths": {"/a": {"get": _op("0.14")}, "/b": {"post": _op("0.14")}},
    }
    assert generate.http_api_contract(spec) == "0.14"


@pytest.mark.parametrize(
    "paths",
    [
        {"/a": {"get": _op("0.14")}, "/b": {"get": _op("0.15")}},
        {"/a": {"get": _op("0.14", "0.15")}},
        {"/a": {"get": {"parameters": []}}},
    ],
)
def test_contract_must_be_one_value(paths: dict[str, Any]) -> None:
    with pytest.raises(SystemExit):
        generate.http_api_contract({"paths": paths})


def test_pinned_spec_contract_matches_generated_version() -> None:
    from omnigraph import HTTP_API_CONTRACT

    spec = json.loads(generate.SPEC.read_text())
    assert generate.http_api_contract(spec) == HTTP_API_CONTRACT
