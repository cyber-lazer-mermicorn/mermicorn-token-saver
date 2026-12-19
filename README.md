# mermicorn-token-saver

**Highest-leverage AI-agent token control plane** (v0.2).

Primary metric: **cost per successful task**.

```
Doctor → Strategy Router → Apply (CLI compact | symbol slice) → Receipt
                ↘ Session loop detector
                ↘ MCP stdio tools
```

## Install

```bash
pip install -e ".[dev]"
mts version   # 0.2.0
pytest -q
```

## Commands

```bash
mts diagnose -f big_log.txt
mts compact -f pytest.out --tool pytest --receipt
mts index -f src/app.py
mts index --tree src --json
mts symbol -f src/app.py -n MyClass --receipt
mts apply src/app.py --mode symbol --symbol MyClass --receipt
mts session-demo --tool Bash --repeats 6
mts mcp          # stdio MCP server
```

## Connector bridge

`mermicorn_token_saver.connector_bridge` is a read-only bridge to the
constellation connectors (Supabase, Stripe, Linear, GitHub, Vercel, Sentry,
Neon, Postman). Every read returns a receipt carrying a SHA-256 content
digest; material is never stored.

```python
from mermicorn_token_saver.connector_bridge import execute_read

result = execute_read("github-repos", input={"page": 1})
result.result_state          # "success" or "error"
result.data["status"]        # degraded when credentials are absent
result.receipt["material_sha256"]
```

Adapters use only the standard library and degrade gracefully without
credentials. External writes require source-bound authorization and are
not exposed by this bridge.

## MCP tools

`diagnose_text` · `compact_cli` · `index_symbols` · `find_symbol` · `session_record_tool` · `session_check`

Wire as:

```json
{
  "mcpServers": {
    "mermicorn-token-saver": {
      "command": "python",
      "args": ["-m", "mermicorn_token_saver.mcp.server"]
    }
  }
}
```

## Design

| Component | Role |
|-----------|------|
| Doctor | Deterministic waste rules (no LLM) |
| Strategy | Layer + action recommendations |
| Symbol index | AST map → slice instead of full file |
| Session tracker | Unbounded tool-loop detection |
| Apply | End-to-end act + receipt |
| CLI processors | git / pytest / npm / cargo / docker |
| MCP | Stdio tools, zero hard deps |

Proprietary — All Rights Reserved. See RIGHTS.md.

Connector read contracts: Supabase health requires `api_key`, `project_id`, and `services` (string or list). Linear issues uses a personal `api_key` with optional `first` (1–100, default 5) and `after` cursor; it returns `page_info` and fails closed on GraphQL errors. The receipt uses canonical UTF-8 JSON and an unkeyed SHA-256 digest, not a cryptographic signature. Known credential inputs are excluded; provider result data remains part of the digest. Do not supply secrets in query parameters or provider material. No authenticated provider requests are made by the test suite.

Sentry issues uses a read-scoped bearer `token` and `organization_id_or_slug`; legacy DSN-only calls degrade without network access. Postman collections uses its documented `X-API-Key` header. Provider documentation: https://docs.sentry.io/api/events/list-an-organizations-issues/ and https://learning.postman.com/api-docs/api-reference/collections/get-collections .
