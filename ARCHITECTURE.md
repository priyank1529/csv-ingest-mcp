# csv-ingest-mcp — Architecture & Publishing Plan

## 1. Purpose

MCP server. Ingests CSV / TSV / Parquet / Excel / JSON / JSONL files into SQL databases (Postgres, SQLite, MySQL, etc. via SQLAlchemy). Exposes tools to LLM clients (Claude Desktop, Cursor, Cline, Continue) so the model can load tabular data on demand without writing custom scripts.

---

## 2. Component Map

```
                   ┌─────────────────────────────┐
                   │  LLM Client (Claude/Cursor) │
                   └──────────────┬──────────────┘
                                  │ MCP (stdio or HTTP)
                                  ▼
                   ┌─────────────────────────────┐
                   │   FastMCP Server (server.py)│
                   │   tools:                    │
                   │   - ingest_file             │
                   │   - upsert_file             │
                   │   - list_tables             │
                   │   - describe_table          │
                   │   - ingest_async            │
                   │   - job_status              │
                   └──────┬──────────────┬───────┘
                          │ sync         │ enqueue
                          ▼              ▼
              ┌─────────────────┐  ┌─────────────────┐
              │  SQLAlchemy     │  │ Celery + Redis  │
              │  Engine         │  │ (broker+backend)│
              └────────┬────────┘  └────────┬────────┘
                       │                    │ worker
                       ▼                    ▼
              ┌─────────────────┐  ┌─────────────────┐
              │   Database      │  │  tasks.py       │
              │ (PG/SQLite/...) │  │ _stream_csv     │
              └─────────────────┘  └────────┬────────┘
                                            │
                                  ┌─────────▼──────────┐
                                  │ watcher.py         │
                                  │ (watchdog daemon)  │
                                  └────────────────────┘
```

---

## 3. Modules

### 3.1 `server.py` — MCP entrypoint
- Builds `FastMCP("csv-ingest")`.
- Each `@mcp.tool()` becomes a tool the LLM can call.
- Sync tools call SQLAlchemy directly. Async tools delegate to Celery.

### 3.2 `tasks.py` — Celery worker
- One Celery app, one task: `csv_ingest.ingest`.
- Reads broker URL from `CSV_MCP_BROKER_URL`, results from `CSV_MCP_RESULT_BACKEND`.
- Streams CSV/TSV via `pandas.read_csv(chunksize=...)` to stay under memory limits for >1M-row files.
- First chunk obeys `if_exists`; remaining chunks forced to `append`.

### 3.3 `watcher.py` — file watcher daemon
- `watchdog.Observer` recursively watches every dir in `CSV_MCP_ALLOWED_DIRS`.
- On `on_created` / `on_moved`, derives table name from filename (`orders_2026-05-05.csv` → `orders`), enqueues Celery task.
- Idempotent against rerun: `if_exists="append"` by default; switch to `replace` via `CSV_MCP_WATCH_IF_EXISTS`.

---

## 4. Request Flow

### 4.1 Sync path (`ingest_file`)
1. LLM calls `ingest_file(path, table, if_exists)`.
2. `_safe_path` → realpath, allowlist check, file-exists check.
3. `_safe_ident` → regex-validate table name (`^[A-Za-z_][A-Za-z0-9_]{0,62}$`).
4. `_read_file` → pandas DataFrame based on extension.
5. `_infer_sql_types` → pandas dtype → SQLAlchemy type.
6. `_align_schema` (optional) → `ALTER TABLE ADD COLUMN` for new fields.
7. `df.to_sql(...)` → write.
8. Return `{table, rows_ingested, columns, altered_columns, inferred_types, source}`.

### 4.2 Async path (`ingest_async` → Celery → result)
1. LLM calls `ingest_async(path, table)` → enqueue → returns `job_id`.
2. Worker picks up task, runs `_stream_csv` in chunks.
3. LLM polls `job_status(job_id)` → `{state: PENDING|STARTED|SUCCESS|FAILURE, result|error|meta}`.

### 4.3 Watcher path
1. File dropped into watched dir.
2. Observer fires `on_created`.
3. Filename → table name (regex strip date suffix, sanitize).
4. `ingest_task.delay(...)` enqueues; worker processes.

### 4.4 Upsert path
1. `upsert_file(path, table, key_columns)`.
2. Read source, dedupe on keys (keep last).
3. Compute key intersection between source and existing table.
4. `DELETE` matching rows, then `INSERT` all source rows.
5. All wrapped in single SQLAlchemy transaction (`eng.begin()`).

---

## 5. Security Model

| Vector                  | Mitigation                                                                 |
|-------------------------|----------------------------------------------------------------------------|
| Path traversal          | `Path.resolve()` + allowlist startswith check (`CSV_MCP_ALLOWED_DIRS`)     |
| SQL injection (idents)  | Regex `^[A-Za-z_][A-Za-z0-9_]{0,62}$` on table names + key columns         |
| SQL injection (values)  | SQLAlchemy parametrized inserts (no string concat)                         |
| OOM on huge files       | Row cap (`CSV_MCP_MAX_ROWS`, default 1M) + chunked streaming in worker     |
| Arbitrary code          | No `eval`, no `pickle`, JSON-only Celery serializer                        |
| DB credential leak      | DSN read from env (`CSV_MCP_DB_URL`); never echoed in tool responses       |
| Read-only need          | Caller can point `CSV_MCP_DB_URL` at a least-privileged user               |

---

## 6. Configuration (env vars)

| Var                          | Default                    | Purpose                          |
|------------------------------|----------------------------|----------------------------------|
| `CSV_MCP_ALLOWED_DIRS`       | (required, `:`-separated)  | Path allowlist                   |
| `CSV_MCP_DB_URL`             | `sqlite:///./csv_ingest.db`| SQLAlchemy DSN                   |
| `CSV_MCP_MAX_ROWS`           | `1000000`                  | Per-file row cap                 |
| `CSV_MCP_CHUNK_SIZE`         | `50000`                    | Streaming chunk rows             |
| `CSV_MCP_BROKER_URL`         | `redis://localhost:6379/0` | Celery broker                    |
| `CSV_MCP_RESULT_BACKEND`     | `redis://localhost:6379/1` | Celery result backend            |
| `CSV_MCP_WATCH_IF_EXISTS`    | `append`                   | Watcher write mode               |

---

## 7. Tool Reference (LLM-facing)

| Tool             | Args                                                     | Returns                                               |
|------------------|----------------------------------------------------------|-------------------------------------------------------|
| `ingest_file`    | path, table, if_exists, sheet, auto_alter, dry_run       | rows_ingested, columns, altered_columns, types        |
| `upsert_file`    | path, table, key_columns, sheet, dedupe_source           | rows_inserted, rows_replaced, rows_deduped            |
| `ingest_async`   | path, table, if_exists, auto_alter                       | job_id, status                                        |
| `job_status`     | job_id                                                   | state, result/error/meta                              |
| `list_tables`    | —                                                        | list[str]                                             |
| `describe_table` | table                                                    | columns, row_count                                    |

---

## 8. Publishing Approach

### 8.1 Distribution channels

| Channel                | Audience                          | Install command                          |
|------------------------|-----------------------------------|------------------------------------------|
| **PyPI**               | Python users, uv/pip              | `uvx csv-ingest-mcp` / `pip install`     |
| **npm (wrapper)**      | Node-first users, `npx` lovers    | `npx csv-ingest-mcp`                     |
| **Docker Hub**         | Containers, remote-MCP hosting    | `docker run priyak/csv-ingest-mcp`       |
| **MCP registry**       | Discovery (modelcontextprotocol)  | listed in registry README                |
| **smithery.ai**        | One-click install for MCP clients | `smithery install csv-ingest-mcp`        |
| **mcp.so**             | Public catalog                    | listing                                  |
| **GitHub release**     | Source tarball + changelog        | `pip install git+https://...`            |

### 8.2 Hosting modes

**Mode A — Local (stdio)**
- User installs via `uvx csv-ingest-mcp`.
- Claude Desktop spawns subprocess; communicates over stdio.
- DB + Redis are user's own.
- Pro: zero ops cost. Con: each user runs own infra.

**Mode B — Remote (HTTP/SSE)**
- We host on Fly.io / Railway / Vercel Fluid Compute.
- Transport: `mcp.run(transport="streamable-http", host="0.0.0.0", port=8000)`.
- Auth: API key via header (`Authorization: Bearer ...`); per-tenant DB DSN injected from KV.
- Multi-tenant: each tenant gets isolated `CSV_MCP_DB_URL` + scoped `CSV_MCP_ALLOWED_DIRS` (S3 bucket prefix).
- Pro: zero install. Con: hosting cost, security surface.

**Mode C — Self-host Docker**
- We publish `Dockerfile` + `docker-compose.yml` (server + worker + redis).
- User runs `docker compose up`; mounts data dir; sets env.
- Pro: prod-ready single-tenant. Con: user manages infra.

### 8.3 Release pipeline (GitHub Actions)

```
tag v0.x.y  ──►  CI runs:
                  - ruff + mypy + pytest
                  - build wheel + sdist (uv build)
                  - publish to PyPI (PYPI_TOKEN)
                  - build Docker image + push (DOCKERHUB_TOKEN)
                  - publish npm wrapper (NPM_TOKEN)
                  - draft GitHub Release w/ changelog
```

### 8.4 Versioning
- SemVer. `0.x` until interface stable.
- Breaking tool-signature changes → minor bump in 0.x, major bump after 1.0.
- Pin MCP SDK; update quarterly.

### 8.5 Registry submission checklist
- [ ] Published to PyPI
- [ ] README has install + 3 client config snippets (Claude Desktop, Cursor, Cline)
- [ ] LICENSE (MIT)
- [ ] At least one demo video / GIF
- [ ] PR to `github.com/modelcontextprotocol/servers` adding entry under `community/`
- [ ] Listing on `mcp.so`, `smithery.ai`
- [ ] Launch posts: r/LocalLLaMA, HN Show, MCP Discord

### 8.6 Open-source hygiene
- MIT LICENSE
- `CONTRIBUTING.md` with dev setup
- `SECURITY.md` with disclosure email
- Issue + PR templates
- `.github/workflows/ci.yml` for tests on every PR

---

## 9. Why This Stack

| Choice                  | Reason                                                                  |
|-------------------------|-------------------------------------------------------------------------|
| FastMCP                 | Official MCP Python SDK; least friction                                 |
| pandas + pyarrow        | Read every common tabular format with one API                           |
| SQLAlchemy              | DB-agnostic; Postgres/MySQL/SQLite/MSSQL out of the box                 |
| Celery + Redis          | Battle-tested async; large-file ingestion can't block MCP request loop  |
| watchdog                | Cross-platform inotify/FSEvents/ReadDirectoryChangesW                   |
| uv                      | Fast install, reproducible lockfile, easy `uvx` distribution            |
| pytest + testcontainers | Real Postgres/Redis in tests, not mocks                                 |

---

## 10. Phase 4 Plan (after approval)

1. **Tests** — pytest suites: unit (helpers), integration (Postgres + Redis via testcontainers), E2E (subprocess MCP client).
2. **Docs** — README with quick-start, full env-var table, three client snippets.
3. **Packaging** — `Dockerfile`, `docker-compose.yml`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`.
4. **CI/CD** — GitHub Actions: lint → test → build → publish on tag.
5. **Publish** — PyPI release, npm wrapper, Docker Hub image.
6. **Promote** — MCP registry PR, smithery.ai, mcp.so, launch posts.
