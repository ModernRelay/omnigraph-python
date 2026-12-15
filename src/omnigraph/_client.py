"""The `Omnigraph` client."""

from __future__ import annotations

import types
from collections.abc import AsyncIterator, Sequence
from typing import Any, Self, cast, get_args

import httpx

from ._errors import ConfigurationError
from ._models import (
    AccessOutput,
    ChangeOutput,
    DiffOutput,
    HealthOutput,
    IndexStatusReportOutput,
    LoadMode,
    LoadOnError,
    LoadReportOutput,
    ReadinessOutput,
    ReadOutput,
    SettingsRequest,
    SnapshotOutput,
)
from ._operations import Operations
from ._receipts import valid_load_check, valid_mutation_receipt
from ._resources import (
    Blobs,
    Branches,
    Changes,
    Cluster,
    Commits,
    Graphs,
    Queries,
    Schema,
    _ndjson,
)
from ._transport import Transport


def _gq_body(
    query: str,
    *,
    name: str | None,
    params: dict[str, Any] | None,
    branch: str | None,
    settings: SettingsRequest | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"query": query}
    if settings is not None:
        body["settings"] = settings
    if name is not None:
        body["name"] = name
    if params is not None:
        body["params"] = params
    if branch is not None:
        body["branch"] = branch
    return body


class Omnigraph:
    """Async client for one `omnigraph-server`, optionally scoped to a graph.

    ```python
    async with Omnigraph("http://127.0.0.1:8080", graph_id="knowledge", token=...) as og:
        result = await og.query("query q() { match { $p: Person } return { $p.name } }")
    ```

    `base_url` is the server root, including any proxy prefix. The client sends
    `Omnigraph-Http-Api: 0.15` on every request, checks it on every response,
    probes `HEAD /healthz` before data requests, follows no redirects, and never
    retries.
    """

    def __init__(
        self,
        base_url: str,
        *,
        graph_id: str | None = None,
        token: str | None = None,
        timeout: float | httpx.Timeout = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        client = httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, transport=transport
        )
        self._init(
            Transport(
                base_url,
                token=token,
                graph_id=graph_id,
                client=client,
                owns_client=True,
            )
        )

    def _init(self, transport: Transport) -> None:
        self._t = transport
        self.branches = Branches(transport)
        self.commits = Commits(transport)
        self.schema = Schema(transport)
        self.graphs = Graphs(transport)
        self.cluster = Cluster(transport)
        self.queries = Queries(transport)
        self.changes = Changes(transport)
        self.blobs = Blobs(transport)
        self.operations = Operations(transport)

    @property
    def base_url(self) -> str:
        return self._t.base_url

    @property
    def graph_id(self) -> str | None:
        return self._t.graph_id

    def graph(self, graph_id: str) -> Omnigraph:
        """A client for another graph on the same server, sharing this client's
        connection pool and credential. Close the original, not this one."""
        scoped = object.__new__(Omnigraph)
        scoped._init(self._t.scoped(graph_id))
        return scoped

    async def aclose(self) -> None:
        await self._t.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: types.TracebackType | None,
    ) -> None:
        await self.aclose()

    def __repr__(self) -> str:
        return f"Omnigraph(base_url={self.base_url!r}, graph_id={self.graph_id!r})"

    # -- probes --------------------------------------------------------------

    async def health(self) -> HealthOutput:
        """Liveness. Unauthenticated."""
        return cast(HealthOutput, await self._t.request("GET", "/healthz"))

    async def readiness(self) -> ReadinessOutput:
        """Readiness. Both 200 and 503 return availability counts; check `ready`."""
        return cast(
            ReadinessOutput,
            await self._t.request("GET", "/readyz", accepted_statuses=(503,)),
        )

    # -- graph-scoped ----------------------------------------------------------

    async def access(
        self,
        *,
        branch: str | None = None,
        target_branch: str | None = None,
        if_actor: str | None = None,
    ) -> AccessOutput:
        """The actions this credential may take, without exposing policy rules."""
        return cast(
            AccessOutput,
            await self._t.request(
                "GET",
                "/access",
                query={"branch": branch, "target_branch": target_branch},
                if_actor=if_actor,
            ),
        )

    async def query(
        self,
        query: str,
        *,
        name: str | None = None,
        params: dict[str, Any] | None = None,
        branch: str | None = None,
        snapshot: str | None = None,
        settings: SettingsRequest | None = None,
        if_actor: str | None = None,
    ) -> ReadOutput:
        """Run a GQ read (`POST /query`). `params` keys match `$name` slots.

        A read ordered by `nearest`, `bm25` or `rrf()` reports `ranking`: the
        search, its score order, whether it was exhaustive, and the columns
        holding the score. `settings` applies request-scope session settings,
        such as `{"change_lineage": "verify"}`; a budget above the server's
        ceiling is refused with `BadRequestError`.
        """
        body = _gq_body(
            query, name=name, params=params, branch=branch, settings=settings
        )
        if snapshot is not None:
            body["snapshot"] = snapshot
        return cast(
            ReadOutput,
            await self._t.request("POST", "/query", body=body, if_actor=if_actor),
        )

    async def mutate(
        self,
        query: str,
        *,
        name: str | None = None,
        params: dict[str, Any] | None = None,
        branch: str | None = None,
        if_graph_commit: str | None = None,
        settings: SettingsRequest | None = None,
        if_actor: str | None = None,
    ) -> ChangeOutput:
        """Run a GQ mutation (`POST /mutate`); its statements publish as one commit.

        With `if_graph_commit` (a read's `graph_commit_id`) the dedicated
        conditional route refuses a moved head with `PreconditionFailedError`;
        it is never downgraded to an unconditional write. `commit: None` is a
        successful no-op. A branch statement (`branch create|delete|merge …`)
        names its own branches: send it without `name`, `params`, `branch`.
        """
        body = _gq_body(
            query, name=name, params=params, branch=branch, settings=settings
        )
        if if_graph_commit is not None:
            return cast(
                ChangeOutput,
                await self._t.request(
                    "POST",
                    "/mutate/if-graph-commit",
                    body=body,
                    headers={"Omnigraph-If-Graph-Commit": if_graph_commit},
                    if_actor=if_actor,
                ),
            )
        result = await self._t.request("POST", "/mutate", body=body, if_actor=if_actor)
        if not valid_mutation_receipt(result):
            raise self._t.invalid_response(
                "POST", "/mutate", "invalid branch merge receipt"
            )
        return cast(ChangeOutput, result)

    async def snapshot(
        self, *, branch: str | None = None, if_actor: str | None = None
    ) -> SnapshotOutput:
        """The latest commit's snapshot on a branch."""
        return cast(
            SnapshotOutput,
            await self._t.request(
                "GET", "/snapshot", query={"branch": branch}, if_actor=if_actor
            ),
        )

    async def index_status(
        self, *, branch: str | None = None, if_actor: str | None = None
    ) -> IndexStatusReportOutput:
        """Read the declared indexes of a branch at one snapshot (server 0.18+)."""
        return cast(
            IndexStatusReportOutput,
            await self._t.request(
                "GET", "/index-status", query={"branch": branch}, if_actor=if_actor
            ),
        )

    async def diff(
        self,
        from_: str,
        to: str,
        *,
        page_token: str | None = None,
        limit: int | None = None,
        kind: Sequence[str] | None = None,
        type: Sequence[str] | None = None,
        op: Sequence[str] | None = None,
        if_actor: str | None = None,
    ) -> DiffOutput:
        """One page of net entity changes between two branches or commits."""
        return cast(
            DiffOutput,
            await self._t.request(
                "GET",
                "/diff",
                query={
                    "from": from_,
                    "to": to,
                    "page_token": page_token,
                    "limit": None if limit is None else str(limit),
                    "kind": kind,
                    "type": type,
                    "op": op,
                },
                if_actor=if_actor,
            ),
        )

    async def export(
        self,
        *,
        branch: str | None = None,
        type_names: Sequence[str] | None = None,
        if_actor: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream a branch's nodes and edges as NDJSON records, without
        buffering them. Breaking out of the loop cancels the download."""
        body: dict[str, Any] = {}
        if branch is not None:
            body["branch"] = branch
        if type_names is not None:
            body["type_names"] = list(type_names)
        async with self._t.stream(
            "POST", "/export", body=body, if_actor=if_actor
        ) as response:
            async for record in _ndjson(response):
                yield record

    def _load_mode(self, mode: LoadMode, path: str) -> LoadMode:
        # Type hints do not protect dynamically populated keyword arguments.
        if not isinstance(mode, str) or mode not in get_args(LoadMode):
            raise ConfigurationError(
                "An explicit load mode is required. Use append for new IDs, "
                "overwrite for entire types, replace for whole rows or upsert "
                "to preserve omitted properties on keyed rows. The merge mode "
                "has been removed.",
                method="POST",
                url=self._t.url(path),
            )
        return mode

    def _checked_load(
        self, path: str, mode: LoadMode, report: LoadReportOutput
    ) -> LoadReportOutput:
        if not valid_load_check(report, mode):
            raise self._t.invalid_response("POST", path, "invalid load check receipt")
        return report

    async def load_ndjson(
        self,
        ndjson: str | bytes,
        *,
        mode: LoadMode,
        branch: str | None = None,
        from_: str | None = None,
        on_error: LoadOnError | None = None,
        max_rejected: int | None = None,
        if_actor: str | None = None,
    ) -> LoadReportOutput:
        """Load a bounded NDJSON batch. Without `from_` the branch must exist.

        Choose `append`, `overwrite`, `replace` or `upsert`. On a matching key,
        `upsert` preserves omitted fields and `replace` clears omitted nullable
        fields. Only `overwrite` refuses `on_error="skip"`.
        A record fault then rejects just that line, up to `max_rejected`
        (default 100). A set-level fault still refuses the entire load.
        Check `status` and `rejected_count` before relying on the result.
        Reconcile an ambiguous outcome before retrying.
        """
        return await self._load_ndjson(
            "/load/ndjson",
            ndjson,
            mode,
            branch,
            from_,
            on_error,
            max_rejected,
            if_actor,
        )

    async def check_load_ndjson(
        self,
        ndjson: str | bytes,
        *,
        mode: LoadMode,
        branch: str | None = None,
        from_: str | None = None,
        on_error: LoadOnError | None = None,
        max_rejected: int | None = None,
        if_actor: str | None = None,
    ) -> LoadReportOutput:
        """Validate a raw batch and its skip limits without creating a branch or commit."""
        path = "/load/ndjson/check"
        report = await self._load_ndjson(
            path, ndjson, mode, branch, from_, on_error, max_rejected, if_actor
        )
        return self._checked_load(path, mode, report)

    async def _load_ndjson(
        self,
        path: str,
        ndjson: str | bytes,
        mode: LoadMode,
        branch: str | None,
        from_: str | None,
        on_error: LoadOnError | None,
        max_rejected: int | None,
        if_actor: str | None,
    ) -> LoadReportOutput:
        mode = self._load_mode(mode, path)
        data = ndjson.encode() if isinstance(ndjson, str) else ndjson
        return cast(
            LoadReportOutput,
            await self._t.request(
                "POST",
                path,
                content=data,
                content_type="application/x-ndjson",
                query={
                    "branch": branch,
                    "from": from_,
                    "mode": mode,
                    "on_error": on_error,
                    "max_rejected": None if max_rejected is None else str(max_rejected),
                },
                if_actor=if_actor,
            ),
        )

    async def load(
        self,
        data: str,
        *,
        mode: LoadMode,
        branch: str | None = None,
        from_: str | None = None,
        if_actor: str | None = None,
    ) -> LoadReportOutput:
        """Load through `POST /load` with the same modes as `load_ndjson`."""
        return await self._load_json("/load", data, mode, branch, from_, if_actor)

    async def check_load(
        self,
        data: str,
        *,
        mode: LoadMode,
        branch: str | None = None,
        from_: str | None = None,
        if_actor: str | None = None,
    ) -> LoadReportOutput:
        """Validate a JSON load without creating a branch or commit."""
        path = "/load/check"
        report = await self._load_json(path, data, mode, branch, from_, if_actor)
        return self._checked_load(path, mode, report)

    async def _load_json(
        self,
        path: str,
        data: str,
        mode: LoadMode,
        branch: str | None,
        from_: str | None,
        if_actor: str | None,
    ) -> LoadReportOutput:
        body: dict[str, Any] = {"data": data, "mode": self._load_mode(mode, path)}
        if branch is not None:
            body["branch"] = branch
        if from_ is not None:
            body["from"] = from_
        return cast(
            LoadReportOutput,
            await self._t.request("POST", path, body=body, if_actor=if_actor),
        )
