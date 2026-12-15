# AGENTS.md

Python SDK for the Omnigraph HTTP API. Reference implementation: `ModernRelay/omnigraph-ts`
(`packages/sdk`), pinned to the same server release. Match its behaviour (contract header,
discovery, no retries, no redirects, receipt validation, error classes); use Python idioms
for names and shapes.

- Set `[tool.omnigraph] server-version` in `pyproject.toml`. Before a server release,
  `server-ref` may pin a full lowercase commit SHA for spec sync and e2e builds.
  Remove it when the release exists. After either change run `scripts/sync_spec.py`,
  `scripts/generate.py`, then e2e against that pin. PyPI publishing requires a tag pin.
- Versioning: the package's major.minor equals the pinned server release's
  (`generate.py --check` enforces it); bump the patch for an SDK-only fix, the minor only with
  `server-version`. The `Omnigraph-Http-Api` contract is read from the spec, never derived
  from the version. The contract changed from 0.14 to 0.15 in server 0.18.2.
- Require an explicit `mode` for loads and checks. Keep `check` off the method signatures.
  `check_load` and `check_load_ndjson` use dedicated routes and verify a `checked`
  receipt. Never fall back to a write.
- `src/omnigraph/_models.py` and `_version.py` are generated; never edit them by hand.
  `scripts/generate.py --check` must pass.
- Public results are the generated `TypedDict`s; do not rename wire fields. Where the spec
  leaves an object open (the recorded-operation record), `_operations.py` types it by hand
  with the wire names.
- Never add automatic retries. A lost write response is `outcome_unknown`, not a retry signal.
- Runtime dependency: `httpx` only.
- Checks: `uv run pytest`, `uv run mypy`, `uv run ruff check .`, `uv run ruff format --check .`;
  e2e with `OMNIGRAPH_TEST_SERVER=1 OMNIGRAPH_BIN_DIR=...` (needs a free local port).
