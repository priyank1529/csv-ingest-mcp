from pathlib import Path

import pandas as pd
import pytest


def test_safe_ident_accepts_valid(env):
    from csv_ingest_mcp.server import _safe_ident

    assert _safe_ident("orders") == "orders"
    assert _safe_ident("orders_2026") == "orders_2026"
    assert _safe_ident("_internal") == "_internal"


@pytest.mark.parametrize(
    "bad",
    ["1bad", "bad-name", "drop;table", "", "a" * 64, "tab le"],
)
def test_safe_ident_rejects_invalid(env, bad):
    from csv_ingest_mcp.server import _safe_ident

    with pytest.raises(ValueError):
        _safe_ident(bad)


def test_safe_path_blocks_outside_allowlist(env, data_dir, tmp_path):
    from csv_ingest_mcp.server import _safe_path

    outside = tmp_path / "outside.csv"
    outside.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError, match="not in allowlist"):
        _safe_path(str(outside))


def test_safe_path_blocks_traversal(env, data_dir):
    from csv_ingest_mcp.server import _safe_path

    with pytest.raises(ValueError):
        _safe_path(str(data_dir / ".." / ".." / "etc" / "passwd"))


def test_ingest_file_csv(env, sample_csv):
    from csv_ingest_mcp.server import ingest_file

    r = ingest_file(str(sample_csv), "people", "replace")
    assert r["rows_ingested"] == 3
    assert r["columns"] == ["id", "name", "created_at"]
    assert r["altered_columns"] == []


def test_ingest_file_dry_run(env, sample_csv):
    from csv_ingest_mcp.server import ingest_file, list_tables

    r = ingest_file(str(sample_csv), "people", "replace", dry_run=True)
    assert r["dry_run"] is True
    assert r["rows"] == 3
    assert "people" not in list_tables()


def test_ingest_auto_alter_adds_column(env, sample_csv, data_dir):
    from csv_ingest_mcp.server import describe_table, ingest_file

    ingest_file(str(sample_csv), "people", "replace")
    extra = data_dir / "extra.csv"
    pd.DataFrame(
        [{"id": 4, "name": "Dave", "created_at": "2026-05-02", "country": "US"}]
    ).to_csv(extra, index=False)
    r = ingest_file(str(extra), "people", "append")
    assert "country" in r["altered_columns"]
    cols = {c["name"] for c in describe_table("people")["columns"]}
    assert "country" in cols


def test_describe_and_list(env, sample_csv):
    from csv_ingest_mcp.server import describe_table, ingest_file, list_tables

    ingest_file(str(sample_csv), "people", "replace")
    assert "people" in list_tables()
    d = describe_table("people")
    assert d["row_count"] == 3
    names = {c["name"] for c in d["columns"]}
    assert names == {"id", "name", "created_at"}


def test_upsert_replaces_and_inserts(env, sample_csv, data_dir):
    import os

    from sqlalchemy import create_engine, text

    from csv_ingest_mcp.server import ingest_file, upsert_file

    ingest_file(str(sample_csv), "people", "replace")
    up = data_dir / "up.csv"
    pd.DataFrame(
        [
            {"id": 2, "name": "Bob-Updated", "created_at": "2026-05-04"},
            {"id": 99, "name": "Zed", "created_at": "2026-04-30"},
        ]
    ).to_csv(up, index=False)
    r = upsert_file(str(up), "people", ["id"])
    assert r["rows_replaced"] == 1
    assert r["rows_inserted"] == 2

    eng = create_engine(os.environ["CSV_MCP_DB_URL"])
    with eng.connect() as c:
        rows = dict(c.execute(text("SELECT id,name FROM people WHERE id IN (2,99)")).fetchall())
    assert rows[2] == "Bob-Updated"
    assert rows[99] == "Zed"


def test_upsert_dedupes_source(env, sample_csv, data_dir):
    from csv_ingest_mcp.server import ingest_file, upsert_file

    ingest_file(str(sample_csv), "people", "replace")
    dup = data_dir / "dup.csv"
    pd.DataFrame(
        [
            {"id": 100, "name": "First", "created_at": "2026-05-01"},
            {"id": 100, "name": "Last", "created_at": "2026-05-02"},
        ]
    ).to_csv(dup, index=False)
    r = upsert_file(str(dup), "people", ["id"], dedupe_source=True)
    assert r["rows_deduped_in_source"] == 1
    assert r["rows_inserted"] == 1


def test_max_rows_enforced(env, data_dir, monkeypatch):
    monkeypatch.setenv("CSV_MCP_MAX_ROWS", "2")
    from importlib import reload

    from csv_ingest_mcp import server as srv

    reload(srv)
    big = data_dir / "big.csv"
    pd.DataFrame({"id": range(5)}).to_csv(big, index=False)
    with pytest.raises(ValueError, match="row limit"):
        srv.ingest_file(str(big), "big", "replace")
