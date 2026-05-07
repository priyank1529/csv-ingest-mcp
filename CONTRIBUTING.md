# Contributing

## Dev setup

```bash
git clone https://github.com/priyak-salot/csv-ingest-mcp
cd csv-ingest-mcp
uv sync
uv run pytest
```

## Workflow

1. Fork + branch (`feat/<name>` or `fix/<name>`).
2. Add tests for any new behavior.
3. Run `uv run pytest` — must pass before PR.
4. Open PR; CI must be green.

## Style

- Type hints required on public functions.
- Format: `ruff format .`
- Lint: `ruff check .`

## Adding a new file format

1. Extend `_read_file` in `src/csv_ingest_mcp/server.py` with a new `suffix` branch.
2. Add at least one fixture + test in `tests/test_server.py`.
3. Update README "Supported formats" list.

## Reporting bugs

Open a GitHub issue with:
- Minimal repro
- `csv-ingest-mcp --version`
- Python version, OS
- Stack trace

## Security

See [SECURITY.md](SECURITY.md). Do not file public issues for vulnerabilities.
