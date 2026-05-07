import os
from pathlib import Path
from typing import Literal

import pandas as pd
from celery import Celery

from csv_ingest_mcp.server import (
    _align_schema,
    _engine,
    _infer_sql_types,
    _read_file,
    _safe_ident,
    _safe_path,
)

_BROKER = os.getenv("CSV_MCP_BROKER_URL", "redis://localhost:6379/0")
_BACKEND = os.getenv("CSV_MCP_RESULT_BACKEND", "redis://localhost:6379/1")
_CHUNK = int(os.getenv("CSV_MCP_CHUNK_SIZE", "50000"))

celery_app = Celery("csv_ingest_mcp", broker=_BROKER, backend=_BACKEND)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    result_expires=3600,
)


def _stream_csv(path: Path, table: str, if_exists: str, auto_alter: bool) -> dict:
    eng = _engine()
    total = 0
    altered: list[str] = []
    first = True
    suffix = path.suffix.lower()
    if suffix not in {".csv", ".tsv"}:
        df = _read_file(path)
        if auto_alter and if_exists == "append":
            altered = _align_schema(eng, table, df)
        df.to_sql(table, eng, if_exists=if_exists, index=False, dtype=_infer_sql_types(df))
        return {"rows": int(len(df)), "altered_columns": altered, "streamed": False}

    sep = "," if suffix == ".csv" else "\t"
    for chunk in pd.read_csv(path, sep=sep, chunksize=_CHUNK):
        if first:
            mode = if_exists
            if auto_alter and if_exists == "append":
                altered = _align_schema(eng, table, chunk)
            first = False
        else:
            mode = "append"
        chunk.to_sql(table, eng, if_exists=mode, index=False, dtype=_infer_sql_types(chunk))
        total += len(chunk)
    return {"rows": total, "altered_columns": altered, "streamed": True}


@celery_app.task(bind=True, name="csv_ingest.ingest")
def ingest_task(
    self,
    path: str,
    table: str,
    if_exists: Literal["fail", "append", "replace"] = "append",
    auto_alter: bool = True,
) -> dict:
    p = _safe_path(path)
    tbl = _safe_ident(table)
    self.update_state(state="STARTED", meta={"path": str(p), "table": tbl})
    result = _stream_csv(p, tbl, if_exists, auto_alter)
    return {
        "table": tbl,
        "rows_ingested": result["rows"],
        "altered_columns": result["altered_columns"],
        "streamed": result["streamed"],
        "source": str(p),
    }
