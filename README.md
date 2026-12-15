# omnigraph

Async Python client for the [Omnigraph](https://github.com/ModernRelay/omnigraph) HTTP API,
generated from `omnigraph-server` **0.18.2** (HTTP contract **0.15**). It mirrors the TypeScript SDK
[`@modernrelay/omnigraph`](https://github.com/ModernRelay/omnigraph-ts): the same routes, the
same contract checks, and the same error model, with Python names.

```sh
pip install omnigraph
```

## Connect and query

The examples use `node Person { name: String @key city: String? }`.

```python
from omnigraph import Omnigraph

async with Omnigraph("http://127.0.0.1:8080", graph_id="knowledge", token=TOKEN) as og:
    result = await og.query(
        "query find($name: String) { match { $p: Person { name: $name } } return { $p.name, $p.city } }",
        params={"name": "Alice"},
    )
    print(result["rows"], result["graph_commit_id"])
```

`base_url` is the server root, including any proxy prefix. Select a graph with `graph_id` or
`og.graph("beta")`, which shares the connection pool. Results are the server's JSON as
`TypedDict`s generated from the server's OpenAPI document; field names are the wire names.
Rows omit null-valued fields.

Every request carries `Omnigraph-Http-Api: 0.15`, every response is checked for it, and a
`HEAD /healthz` discovery precedes each data request. The client follows no redirects and
never retries.

## Versions

Upgrade the client and server together. The package tracks the server's major and minor
versions and has its own patch number. `SERVER_VERSION` and `HTTP_API_CONTRACT` come from
the pinned server specification. Discovery refuses a different contract before sending data.

| Python package | Server | HTTP contract |
| --- | --- | --- |
| `omnigraph==0.18.1` | 0.18.2 | 0.15 |
| `omnigraph==0.18.0` | 0.18.1 | 0.14 |

When upgrading, review every load and keyed mutation. A keyed GQ `insert` now refuses an
existing key. Use `upsert` to preserve omitted fields or `replace` to write whole rows.

## Write and verify

```python
changed = await og.mutate(
    "query move($name: String, $city: String) { update Person set { city: $city } where name = $name }",
    params={"name": "Alice", "city": "Rome"},
    if_graph_commit=result["graph_commit_id"],
)
```

A successful mutation returns its commit receipt; `commit: None` is a successful no-op. With
`if_graph_commit` the conditional route refuses a moved head with `PreconditionFailedError`.

Branches, merges, and unpublished commits:

```python
await og.branches.create("review")
await og.mutate(insert_query, params=..., branch="review")
merged = await og.branches.merge("review", delete_branch=True)
```

Merge and mutation receipts are validated; a receipt that does not name the requested
operation raises `ApiContractError`.

`og.branches.list_detailed()` adds `details` for each branch the credential may read.
`writer_epoch` and `held` describe the server's writer claim. Branches whose creation or
retirement was interrupted lack `head`, `from_commit_id` and `updated_at`. A pending
retirement also sets `retirement_pending` to true.

## Ranked reads, settings, and parameters

A read ordered by `nearest`, `bm25` or `rrf()` reports how it ranked its rows:

```python
read = await og.query(
    "query near($v: Vector(2)) { match { $s: Spot } return { $s.slug, nearest($s.at, $v) as dist } "
    "order { nearest($s.at, $v) } limit 10 }",
    params={"v": [0.1, 0.2]},
)
read[
    "ranking"
]  # {"by": "nearest", "order": "ascending", "exhaustive": True, "score_columns": ["dist"]}
```

`query`, `mutate` and `branches.merge` take `settings`, the request's session settings (for
example `{"change_lineage": "verify"}`). A resource budget above the server's ceiling is refused
with `BadRequestError`. A `U64` parameter carries its whole range, up to `2**64 - 1`; Python
integers are sent exactly.

## Streams, loads, feeds, and blobs

```python
# NDJSON, not buffered
async for row in og.export(type_names=["Person"]):
    ...
# One batch, up to 32 MiB
report = await og.load_ndjson(ndjson_text, branch="main", mode="upsert")
print(report["status"], report["total_entities"])
# One bounded feed page
page = await og.changes.poll(start="beginning", limit=100)
# A snapshot, then {"baseline": ...}
async for record in og.changes.baseline():
    ...
await og.blobs.put(b"...", entity="node", type="Doc", id="d1", property="body")
await og.queries.invoke("people", params={"name": "Ada"})
```

Both `load` (JSON, up to 1 MiB) and `load_ndjson` (raw NDJSON) **write data**.
Use `check_load` or `check_load_ndjson` to validate the same input without publishing
a commit or creating a branch.

```python
preview = await og.check_load_ndjson(ndjson_text, mode="upsert", branch="main")
print(preview["status"], preview["total_entities"])
```

Checks use dedicated routes and never fall back to a write. They require write permission.
A `checked` report confirms validation against the current graph. A later write can still
fail if the graph changes. All four methods require an explicit `mode` and refuse the
`check` keyword. The old `merge` spelling is rejected before any network request.
Use `replace` for its former whole-row behavior.

| Mode | Effect |
| --- | --- |
| `append` | Add rows and refuse an existing ID. |
| `upsert` | Match by `@key`. Preserve omitted fields on existing rows. Supply all required fields when adding a new row. |
| `replace` | Write complete rows by ID. Omitted nullable fields become null, including Blobs and vectors. |
| `overwrite` | Replace every type represented in the batch. Rows absent from the batch disappear from those types. |

For `upsert`, an explicit JSON `null` clears a nullable field. An omitted field keeps its
previous value. The load fails if the same key appears twice or if the server cannot
preserve an omitted external Blob reference.

By default a bad record fails the load. With `on_error="skip"`, raw NDJSON
loads in `append`, `replace` or `upsert` mode can reject individual bad records and publish
the rest in one commit.

```python
report = await og.load_ndjson(
    ndjson_text, mode="upsert", on_error="skip", max_rejected=5
)
print(report["status"], report["rejected_count"])
for record in report.get("rejected", []):
    print(record["line"], record["reason"])
```

Exceeding `max_rejected` (default 100) or violating a constraint across records fails the
whole load. If every record is rejected, `status` is `nothing_published` and `commit` is
`None`. A `published` report names the commit and carries `indexes_not_current` for the
touched types. If the index check fails, the report carries `index_check_error` instead.
The load still published. Use `await og.index_status(branch="main")` to inspect every
declared index on a branch without building any.

## Recorded operations

A cluster server started with `OMNIGRAPH_OPERATION_ROUTES=true` runs `optimize` on a graph's
`main` while it serves, as a recorded operation tracked by an id the caller chose (server
0.16+; every route needs the `maintain` action on `main`):

```python
from omnigraph import new_operation_id

op_id = new_operation_id()  # keep it: after a lost response, look it up, never resubmit
await og.operations.optimize(op_id, datasets=["node:Person"], max_gate_hold_ms=30_000)
# A timeout ends the wait, not the run: it keeps going on the server.
async with asyncio.timeout(600):
    done = await og.operations.wait(op_id)
operation = done.get("operation")
if done["lookup"] == "unknown" or operation is None:
    ...  # the record no longer holds the id; never resubmit the same work under it
elif operation["state"] == "succeeded":
    for dataset in operation["outcome"].get("datasets", []):
        print(dataset["type_key"], dataset["outcome"], dataset.get("reason"))
```

`get` and `wait` answer `lookup: "unknown"` for an id the record does not hold; that does not
prove the operation never ran. Resubmitting an id returns its record only while the server's
record still holds it (up to the 32 newest terminal operations) and the request is the same; an
evicted id is refused as expired. Every reply must be a receipt for the id, or the call raises
`ApiContractError`. `wait` polls only the lookup and lets any error end the wait; retrying a
lookup is always safe, a 500 `outcome_unknown` included (a lookup can settle a publication in
doubt).

`cancel` is best effort. The first accepted `cancellation_request` records the actor (`by`)
and timestamp (`at`) through every ending. A run already `publishing` records the request
and finishes publication. Only the terminal state `cancelled` means the run stopped.
A succeeded run may still have deferred or failed datasets: read
`operation["outcome"]["datasets"]`. The record's types (`Operation`, `OperationResult`) are
written by hand from the server's record, which the OpenAPI document leaves open.

A merge with `dry_run=True` is a read: a lost answer is not `outcome_unknown`, while a reply
that contradicts the dry run is.

## Tracing

The server reads W3C `traceparent` and `tracestate`. The client takes an
`httpx.AsyncBaseTransport`, so add the headers with one that wraps the default:

```python
class Traced(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["traceparent"] = current_traceparent()  # from your tracer
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


og = Omnigraph(
    url, graph_id="g", token=TOKEN, transport=Traced(httpx.AsyncHTTPTransport())
)
```

## Errors

Every error is an `OmnigraphError` subclass chosen by status and `code` (`ConflictError`,
`PreconditionFailedError`, `PayloadTooLargeError`, `GraphUnavailableError`, ...). Each carries:

- `disposition`: the server's `effects` (`none`, `partial`, `unknown`) and next `action`;
- `request_dispatched`: whether the request may have reached the server;
- `outcome_unknown`: a write may have taken effect — reconcile before retrying. The server's
  word decides on any route, reads included; only a reply without one falls back to the route.

A code's class refines its status's: `NotAdmittedError` is the `ForbiddenError` for an OIDC
identity the server does not admit (signing in again will not help; the operator must admit
it), and `GraphUnavailableError` is the `ServiceUnavailableError` for a graph that is not
served. `WriterFencedError` is the `ConflictError` for a write without a current writer
claim. Its `writer_fenced` property names the epochs and any relevant cluster admissions.
Other error details include `ConflictError.merge_conflicts`, `.key_conflict`,
`.read_set_conflict`, `PreconditionFailedError.precondition_failure`,
`PayloadTooLargeError.resource_limit`, `GoneError.change_feed_gap`, and so on.

A graph with no applied policy refuses every action, reads included, with `ForbiddenError`
unless the operator enables `OMNIGRAPH_ALLOW_READS_WITHOUT_POLICY=1` for static-token reads.

The token never appears in a `repr` or an error message.

## Cluster deployments

`og.cluster.plan/apply/status/get_deployment` submit and observe captured deployment bundles.
Bundles are opaque here, as in the TypeScript SDK; for operator work use
`omnigraph cluster plan/apply --target NAME --config DIR`.

## Development

```sh
uv sync
uv run pytest                      # unit tests (mocked transport)
OMNIGRAPH_TEST_SERVER=1 OMNIGRAPH_BIN_DIR=/path/to/binaries uv run pytest tests/test_e2e.py
uv run python scripts/generate.py --check   # generated files match spec/openapi.json
uv run mypy && uv run ruff check . && uv run ruff format --check .
```

`[tool.omnigraph]` in `pyproject.toml` pins the server. By default spec sync uses
`v<server-version>` and CI checks the release binaries' checksum. Before a release,
set `server-ref` to a full lowercase commit SHA. CI verifies that commit and its
`openapi.json` against the SDK copy, then builds `omnigraph` and `omnigraph-server`
from it. For local tests, point `OMNIGRAPH_BIN_DIR` at the corresponding binaries.

Remove `server-ref` once the release is available. PyPI publishing is blocked while it
is set. After any pin change, run `uv run python scripts/sync_spec.py`, then
`uv run python scripts/generate.py` and rerun the tests against the new pin.
