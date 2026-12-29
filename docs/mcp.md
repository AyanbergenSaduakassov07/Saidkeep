# MCP Server

Saidkeep exposes a [Model Context Protocol](https://modelcontextprotocol.io/) server mounted at `/mcp` inside the FastAPI process, using FastMCP's stateless Streamable HTTP transport (`path="/"`, `transport="http"`, `stateless_http=True`).

It uses the same `SAIDKEEP_API_KEY` bearer authentication as the REST API (or per-user tokens when `SAIDKEEP_TEAMS=1`), and calls the same service layer as the REST routes. Every tool call over HTTP is logged to the org audit log.

## Connecting a client

```bash
claude mcp add --transport http saidkeep http://127.0.0.1:8470/mcp \
  --header "Authorization: Bearer $SAIDKEEP_API_KEY"
```

To inspect tools interactively:

```bash
npx @modelcontextprotocol/inspector
```

Point it at `http://127.0.0.1:8470/mcp` with the header `Authorization: Bearer <SAIDKEEP_API_KEY>`.

## Organization resolution

- **Single-org / legacy mode:** Tools resolve the organization via `SAIDKEEP_ORG_ID` when pinned, or use the only organization in the database. If multiple organizations exist and none is pinned, tools refuse to run.
- **Teams mode (`SAIDKEEP_TEAMS=1`):** Direct (non-HTTP) calls raise `ValueError`; requests must arrive over authenticated HTTP so `current_org_user(request)` resolves the caller's org and role.

## Tools

All tools are defined in `backend/mcp_server/tools.py`. Reads are open to any authenticated user; `update_record_status` is the only write tool and requires a role with `can_write`. Nothing creates or deletes.

### `list_meetings` (read)

List visible meetings, newest first.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `limit` | `int` | `20` | Clamped to `1..100` (`MAX_MEETINGS = 100`) |
| `status` | `str \| None` | `None` | Optional exact `Meeting.status` filter |

**Returns:** `list[dict]` — each item has `id`, `title`, `status`, `language`, `date` (ISO-8601 from `actual_start`, `scheduled_start`, or `created_at`, else `None`).

### `list_commitments` (read)

List visible commitments and action items, most overdue first.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `overdue` | `bool \| None` | `None` | Pass `true` for overdue items only |
| `limit` | `int` | `50` | Clamped to `1..200` (`MAX_COMMITMENTS = 200`) |

**Returns:** `list[dict]` — serialized commitment view objects (`vars(item)` from `backend.meetings.commitments.list_commitments`).

### `ask` (read)

Answer a question from visible meetings and documents with citations back to the source.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `question` | `str` | *(required)* | Truncated to 1000 chars (`question[:1000]`) |
| `answer_language` | `str \| None` | `None` | Optional language override for the generated answer |

**Returns:** `dict` with:
- `answer` — generated answer string
- `not_discussed` — boolean flag when retrieval finds no relevant evidence
- `citations` — `list[dict]` (`[vars(c) for c in result.citations]`)

### `prepare_brief` (read)

Pre-meeting brief for a project: open commitments, unresolved decisions, and recent changes, each with its source.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `project` | `str` | *(required)* | Stripped and truncated to 200 chars; raises `ValueError` if empty |

**Returns:** `dict` — `dataclasses.asdict(brief)` plus `is_empty` and `item_count`.

### `list_records` (read)

List ledger records (`decision`, `action_item`, `commitment`, etc.), overdue first.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `kind` | `str \| None` | `None` | Optional single record kind filter |
| `status` | `str \| None` | `None` | Optional status filter |
| `overdue` | `bool \| None` | `None` | Optional overdue filter |
| `counterparty` | `str \| None` | `None` | Optional counterparty match |
| `limit` | `int` | `50` | Clamped to `1..200` (`MAX_RECORDS = 200`) |

**Returns:** `list[dict]` — serialized ledger record views (`vars(item)` from `ledger.list_records`).

### `get_record` (read)

Fetch one ledger record with its full status history.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `kind` | `str` | *(required)* | Record kind |
| `record_id` | `str` | *(required)* | Record ID |

**Returns:** `dict` with:
- `record` — `vars(record)` (evidence appears as quotes on the record)
- `history` — `list[dict]`, each with `from`, `to`, `reason`, `actor_id`, `at` (ISO-8601)

### `update_record_status` (write)

Change a ledger record's status. Recorded in its hash-chained history under the caller. Raises `PermissionError` if `not actor.can_write`.

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `kind` | `str` | *(required)* | Record kind |
| `record_id` | `str` | *(required)* | Record ID |
| `status` | `str` | *(required)* | New status |
| `reason` | `str \| None` | `None` | Optional reason stored in the history entry |

**Returns:** `dict` — updated ledger record view (`vars(view)`).

### `counterparty_history` (read)

All ledger records that name a counterparty (partial, case-insensitive match).

| Parameter | Type | Default | Limits / notes |
|---|---|---|---|
| `counterparty` | `str` | *(required)* | Partial, case-insensitive counterparty query |
| `limit` | `int` | `50` | Clamped to `1..200` (`MAX_RECORDS = 200`) |

**Returns:** `list[dict]` — delegates to `list_records_tool(counterparty=counterparty, limit=limit)`.
