"""Receipt validation never raises on an incomplete receipt."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from omnigraph import ApiContractError, Omnigraph
from omnigraph._receipts import valid_merge, valid_mutation_receipt

CONTRACT = {"Omnigraph-Http-Api": "0.14"}

COMMIT = {
    "kind": "published",
    "published": True,
    "graph_commit_id": "c1",
    "graph_manifest_version": 3,
    "graph_branch": "main",
    "parent_commit_id": "p1",
    "merged_parent_commit_id": "p2",
    "actor_id": None,
}


def _merge_body(**drop: bool) -> dict[str, Any]:
    body: dict[str, Any] = {
        "source": "s",
        "target": "main",
        "outcome": "merged",
        "commit": dict(COMMIT),
    }
    for key in drop:
        body.pop(key, None)
    return body


def _mutation_body(**outcome: Any) -> dict[str, Any]:
    merged: dict[str, Any] = {"kind": "merged", "merge": "merged", "target": "main"}
    for key, value in outcome.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return {"outcome": merged, "commit": dict(COMMIT), "actor_id": None}


def _client(body: dict[str, Any]) -> Omnigraph:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers=CONTRACT)
        return httpx.Response(200, json=body, headers=CONTRACT)

    return Omnigraph(
        "http://og.test", graph_id="g", transport=httpx.MockTransport(handler)
    )


def _valid_merge(output: Any) -> bool:
    return valid_merge(
        output,
        source="s",
        target="main",
        as_commit=False,
        delete_branch=False,
        dry_run=False,
    )


def test_valid_merge_accepts_complete_receipt() -> None:
    assert _valid_merge(_merge_body()) is True


def test_valid_merge_missing_outcome_is_invalid() -> None:
    assert _valid_merge(_merge_body(outcome=True)) is False


def test_valid_merge_missing_target_is_invalid() -> None:
    assert _valid_merge(_merge_body(target=True)) is False


@pytest.mark.parametrize("drop", ["merge", "target"])
def test_mutation_receipt_missing_outcome_field_is_invalid(drop: str) -> None:
    assert valid_mutation_receipt(_mutation_body(**{drop: None})) is False  # type: ignore[arg-type]


def test_mutation_receipt_complete_is_valid() -> None:
    assert valid_mutation_receipt(_mutation_body()) is True  # type: ignore[arg-type]


@pytest.mark.parametrize("drop", ["outcome", "target"])
async def test_branches_merge_incomplete_receipt_is_contract_error(drop: str) -> None:
    async with _client(_merge_body(**{drop: True})) as og:
        with pytest.raises(ApiContractError) as info:
            await og.branches.merge("s")
    assert info.value.outcome_unknown is True


@pytest.mark.parametrize("drop", ["merge", "target"])
async def test_mutate_incomplete_merged_outcome_is_contract_error(drop: str) -> None:
    async with _client(_mutation_body(**{drop: None})) as og:
        with pytest.raises(ApiContractError) as info:
            await og.mutate("branch merge s into main")
    assert info.value.outcome_unknown is True
