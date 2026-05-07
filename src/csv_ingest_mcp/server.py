import os
import re
from pathlib import Path
from typing import Literal

import pandas as pd
from mcp.server.fastmcp import FastMCP
from sqlalchemy import (
    Column,
    MetaData,
    Table,
    create_engine,
    inspect,
    select,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.types import TypeEngine

mcp = FastMCP("csv-ingest")

_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")
_MAX_ROWS = int(os.getenv("CSV_MCP_MAX_ROWS", "1000000"))


def _allowed_dirs() -> list[Path]:
    raw = os.getenv("CSV_MCP_ALLOWED_DIRS", "").strip()
    if not raw:
        return []
    return [Path(d).resolve() for d in raw.split(":") if d]


def _safe_path(p: str) -> Path:
    rp = Path(p).expanduser().resolve()
    dirs = _allowed_dirs()
    if not dirs:
        raise ValueError("CSV_MCP_ALLOWED_DIRS not set")
    if not any(str(rp).startswith(str(d)) for d in dirs):
        raise ValueError(f"path not in allowlist: {rp}")
    if not rp.is_file():
        raise ValueError(f"file not found: {rp}")
    return rp


def _safe_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"invalid identifier: {name}")
    return name


def _engine() -> Engine:
    url = os.getenv("CSV_MCP_DB_URL", "sqlite:///./csv_ingest.db")
    return create_engine(url, future=True)


def _read_file(path: Path, sheet: str | int | None = None) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(path)
    if suffix == ".tsv":
        return pd.read_csv(path, sep="\t")
    if suffix in {".parquet", ".pq"}:
        return pd.read_parquet(path)
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(path, sheet_name=sheet if sheet is not None else 0)
    if suffix == ".json":
        return pd.read_json(path)
    if suffix == ".jsonl" or suffix == ".ndjson":
        return pd.read_json(path, lines=True)
    raise ValueError(f"unsupported file type: {suffix}")


def _infer_sql_types(df: pd.DataFrame) -> dict[str, TypeEngine]:
    from sqlalchemy.types import (
        BigInteger,
        Boolean,
        DateTime,
        Float,
        Text,
    )

    mapping: dict[str, TypeEngine] = {}
    for col, dtype in df.dtypes.items():
        s = str(dtype)
        if s.startswith("int"):
            mapping[col] = BigInteger()
        elif s.startswith("float"):
            mapping[col] = Float()
        elif s == "bool":
            mapping[col] = Boolean()
        elif s.startswith("datetime"):
            mapping[col] = DateTime()
        else:
            mapping[col] = Text()
    return mapping


def _align_schema(eng: Engine, table: str, df: pd.DataFrame) -> list[str]:
    """Add missing columns to existing table. Return list of added cols."""
    insp = inspect(eng)
    if table not in insp.get_table_names():
        return []
    existing = {c["name"] for c in insp.get_columns(table)}
    new_cols = [c for c in df.columns if c not in existing]
    if not new_cols:
        return []
    types = _infer_sql_types(df)
    added: list[str] = []
    with eng.begin() as conn:
        for col in new_cols:
            col_safe = _safe_ident(str(col))
            sql_type = types[col].compile(eng.dialect)
            conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{col_safe}" {sql_type}'))
            added.append(col_safe)
    return added


@mcp.tool()
def ingest_file(
    path: str,
    table: str,
    if_exists: Literal["fail", "append", "replace"] = "append",
    sheet: str | int | None = None,
    auto_alter: bool = True,
    dry_run: bool = False,
) -> dict:
    """Ingest CSV/TSV/Parquet/Excel/JSON/JSONL into a database table.

    Args:
        path: absolute path to file (must be within CSV_MCP_ALLOWED_DIRS)
        table: target table name
        if_exists: fail | append | replace
        sheet: Excel sheet name or index (default 0)
        auto_alter: add missing columns to existing table
        dry_run: parse and validate, but do not write
    """
    p = _safe_path(path)
    tbl = _safe_ident(table)
    df = _read_file(p, sheet=sheet)
    if len(df) > _MAX_ROWS:
        raise ValueError(f"file exceeds row limit ({len(df)} > {_MAX_ROWS})")
    inferred = {k: str(v) for k, v in _infer_sql_types(df).items()}
    if dry_run:
        return {
            "dry_run": True,
            "table": tbl,
            "rows": int(len(df)),
            "columns": list(df.columns),
            "inferred_types": inferred,
            "source": str(p),
        }
    eng = _engine()
    altered: list[str] = []
    if auto_alter and if_exists == "append":
        altered = _align_schema(eng, tbl, df)
    try:
        df.to_sql(tbl, eng, if_exists=if_exists, index=False, dtype=_infer_sql_types(df))
    except Exception as e:
        raise RuntimeError(f"ingest failed: {e}") from e
    return {
        "table": tbl,
        "rows_ingested": int(len(df)),
        "columns": list(df.columns),
        "altered_columns": altered,
        "inferred_types": inferred,
        "source": str(p),
    }


@mcp.tool()
def upsert_file(
    path: str,
    table: str,
    key_columns: list[str],
    sheet: str | int | None = None,
    dedupe_source: bool = True,
) -> dict:
    """Upsert rows into table on key_columns. Existing rows replaced; new rows inserted.

    Args:
        path: source file path
        table: target table (must exist)
        key_columns: columns forming the unique key
        sheet: Excel sheet
        dedupe_source: drop duplicate keys in source, keep last
    """
    p = _safe_path(path)
    tbl = _safe_ident(table)
    keys = [_safe_ident(k) for k in key_columns]
    if not keys:
        raise ValueError("key_columns required")
    df = _read_file(p, sheet=sheet)
    if len(df) > _MAX_ROWS:
        raise ValueError(f"file exceeds row limit ({len(df)} > {_MAX_ROWS})")
    missing = [k for k in keys if k not in df.columns]
    if missing:
        raise ValueError(f"key columns missing in source: {missing}")
    if dedupe_source:
        before = len(df)
        df = df.drop_duplicates(subset=keys, keep="last")
        deduped = before - len(df)
    else:
        deduped = 0

    eng = _engine()
    insp = inspect(eng)
    if tbl not in insp.get_table_names():
        raise ValueError(f"table not found: {tbl}")
    _align_schema(eng, tbl, df)

    md = MetaData()
    target = Table(tbl, md, autoload_with=eng)

    deleted = 0
    inserted = 0
    with eng.begin() as conn:
        existing_keys = set()
        cols = [target.c[k] for k in keys]
        rows = conn.execute(select(*cols)).fetchall()
        existing_keys = {tuple(r) for r in rows}
        src_keys = {tuple(r) for r in df[keys].itertuples(index=False, name=None)}
        to_replace = existing_keys & src_keys
        if to_replace:
            for key_tuple in to_replace:
                conds = [target.c[k] == v for k, v in zip(keys, key_tuple)]
                from sqlalchemy import and_, delete

                conn.execute(delete(target).where(and_(*conds)))
                deleted += 1
        df.to_sql(tbl, conn, if_exists="append", index=False)
        inserted = len(df)

    return {
        "table": tbl,
        "rows_inserted": inserted,
        "rows_replaced": deleted,
        "rows_deduped_in_source": deduped,
        "key_columns": keys,
        "source": str(p),
    }


@mcp.tool()
def list_tables() -> list[str]:
    """List all tables in the configured database."""
    return inspect(_engine()).get_table_names()


@mcp.tool()
def describe_table(table: str) -> dict:
    """Return column names, types, and row count for a table."""
    tbl = _safe_ident(table)
    eng = _engine()
    insp = inspect(eng)
    if tbl not in insp.get_table_names():
        raise ValueError(f"table not found: {tbl}")
    cols = [
        {"name": c["name"], "type": str(c["type"]), "nullable": c.get("nullable", True)}
        for c in insp.get_columns(tbl)
    ]
    with eng.connect() as conn:
        n = conn.execute(text(f'SELECT COUNT(*) FROM "{tbl}"')).scalar_one()
    return {"table": tbl, "columns": cols, "row_count": int(n)}


@mcp.tool()
def ingest_async(
    path: str,
    table: str,
    if_exists: Literal["fail", "append", "replace"] = "append",
    auto_alter: bool = True,
) -> dict:
    """Enqueue an ingest job to Celery for large files / streaming.

    Returns job_id; poll job_status() to check progress.
    """
    p = _safe_path(path)
    tbl = _safe_ident(table)
    from csv_ingest_mcp.tasks import ingest_task

    r = ingest_task.delay(str(p), tbl, if_exists, auto_alter)
    return {"job_id": r.id, "table": tbl, "source": str(p), "status": "QUEUED"}


@mcp.tool()
def job_status(job_id: str) -> dict:
    """Inspect a Celery job by id. Returns state and result if done."""
    from csv_ingest_mcp.tasks import celery_app

    r = celery_app.AsyncResult(job_id)
    out: dict = {"job_id": job_id, "state": r.state}
    if r.state == "SUCCESS":
        out["result"] = r.result
    elif r.state == "FAILURE":
        out["error"] = str(r.result)
    elif r.state == "STARTED":
        out["meta"] = r.info if isinstance(r.info, dict) else None
    return out


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
