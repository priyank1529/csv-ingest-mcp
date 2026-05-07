import os
import re
import sys
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from csv_ingest_mcp.server import _allowed_dirs, _safe_ident
from csv_ingest_mcp.tasks import ingest_task

_SUPPORTED = {".csv", ".tsv", ".parquet", ".pq", ".xlsx", ".xls", ".json", ".jsonl", ".ndjson"}
_DATE_SUFFIX = re.compile(r"_\d{4}-\d{2}-\d{2}$")


def _filename_to_table(path: Path) -> str:
    stem = path.stem.lower()
    stem = _DATE_SUFFIX.sub("", stem)
    stem = re.sub(r"[^a-z0-9_]", "_", stem)
    if not stem:
        stem = "ingested"
    if not (stem[0].isalpha() or stem[0] == "_"):
        stem = f"t_{stem}"
    return _safe_ident(stem)


class _Handler(FileSystemEventHandler):
    def __init__(self, if_exists: str = "append") -> None:
        self.if_exists = if_exists

    def _maybe_enqueue(self, src: str) -> None:
        p = Path(src)
        if p.suffix.lower() not in _SUPPORTED:
            return
        if not p.is_file():
            return
        try:
            table = _filename_to_table(p)
        except ValueError as e:
            print(f"[skip] {p}: {e}", file=sys.stderr)
            return
        try:
            r = ingest_task.delay(str(p), table, self.if_exists, True)
            print(f"[queued] {p} -> {table} job={r.id}")
        except Exception as e:
            print(f"[error] enqueue failed {p}: {e}", file=sys.stderr)

    def on_created(self, event) -> None:
        if event.is_directory:
            return
        self._maybe_enqueue(event.src_path)

    def on_moved(self, event) -> None:
        if event.is_directory:
            return
        self._maybe_enqueue(event.dest_path)


def main() -> None:
    dirs = _allowed_dirs()
    if not dirs:
        print("CSV_MCP_ALLOWED_DIRS not set", file=sys.stderr)
        sys.exit(2)
    if_exists = os.getenv("CSV_MCP_WATCH_IF_EXISTS", "append")
    handler = _Handler(if_exists=if_exists)
    obs = Observer()
    for d in dirs:
        obs.schedule(handler, str(d), recursive=True)
        print(f"[watch] {d}")
    obs.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        obs.stop()
    obs.join()


if __name__ == "__main__":
    main()
